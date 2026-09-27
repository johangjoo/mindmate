from __future__ import annotations

"""센서 확률의 연속값을 등장·자세변화·충격 같은 사건으로 변환합니다."""

from .models import Event, Observation
from .state import TemporalState


class EventDetector:
    """연속 모델 출력을 사람이 이해할 수 있는 변화 사건으로 축약한다."""

    def __init__(self, thresholds: dict[str, float] | None = None):
        # get() 기본값은 이전 코드의 고정값입니다. 오래된 설정 파일로 실행해도
        # 동작이 깨지지 않게 유지하면서 default.json에서는 값을 조절할 수 있습니다.
        self.t = thresholds or {}

    def update(self, observation: Observation, state: TemporalState) -> list[Event]:
        """새 관찰을 이전 상태와 비교해 사건을 만들고 상태를 갱신합니다.

        이 메서드는 state를 직접 변경합니다. 따라서 동일 Observation을 같은
        state에 두 번 넣으면 결과가 달라질 수 있으며, 호출은 프레임당 한 번이어야 합니다.
        """
        now = observation.timestamp
        visual, audio = observation.visual, observation.audio
        events: list[Event] = []

        present = visual.person_count > 0
        if present and not state.person_present:
            events.append(Event("user_appeared", now, max(0.55, visual.confidence), ["화면에 사람이 감지됨"]))
        elif not present and state.person_present:
            events.append(Event("user_disappeared", now, 0.7, ["이전 프레임의 사람이 더 이상 감지되지 않음"]))

        if present and state.posture not in ("unknown", visual.posture) and visual.posture != "unknown":
            events.append(Event("posture_changed", now, visual.confidence, [f"{state.posture} → {visual.posture}"]))
        # 큰 충격음 기준이다. 낮추면 문 닫힘이나 책 낙하도 더 자주 사건이 된다.
        # 상황 Trigger에서는 자세 급락과 후속 정지까지 다시 확인해 사고 단정을 막는다.
        if audio.impact >= self.t.get("impact_probability", 0.72):
            events.append(Event("large_impact", now, audio.impact, [f"충격음 확률 {audio.impact:.2f}"]))
        # 한 프레임의 몸 중심 하강량이다. 빠르게 앉거나 물건을 줍는 동작의 오탐을 줄이기 위해 높게 둔다.
        if visual.vertical_drop >= 0.65:
            events.append(Event("rapid_vertical_drop", now, visual.vertical_drop, [f"수직 위치 급변 {visual.vertical_drop:.2f}"]))

        next_activity = self._infer_activity(observation)
        if next_activity != state.activity:
            if state.activity != "idle":
                events.append(Event("activity_ended", now, 0.65, [state.activity]))
            if next_activity != "idle":
                events.append(Event("activity_started", now, 0.7, [next_activity]))
            state.activity = next_activity
            state.activity_started_at = now
            # 새 활동 세션에서는 확인 질문을 다시 한 번 할 수 있습니다.
            state.activity_question_asked = False

        # 대화 시작 사건은 현재 확률이 높고 직전 4초 평균은 낮을 때 한 번만 만든다.
        if audio.conversation >= 0.65 and state.recent_ratio("conversation", 4, now) < 0.4:
            events.append(Event("conversation_started", now, audio.conversation, ["음성 활동과 대화 분류가 함께 높음"]))
        # 한두 번의 비슷한 음은 이후 musical_activity 지속 시간 조건에서 다시 걸러진다.
        if audio.humming >= 0.65:
            events.append(Event("humming_observed", now, audio.humming, ["흥얼거림 후보음 감지"]))

        state.person_present = present
        state.person_count = visual.person_count
        state.posture = visual.posture
        if present:
            state.last_seen_at = now
        state.observations.append(observation)
        state.recent_events.extend(events)
        return events

    def _infer_activity(self, observation: Observation) -> str:
        """현재 프레임의 단서를 우선순위대로 하나의 활동 이름으로 축약합니다."""
        visual, audio = observation.visual, observation.audio

        # 음향 활동은 카메라의 사람·자세·물체 인식과 독립적으로 판단한다.
        # Raspberry Pi 카메라 각도나 조명 때문에 자세를 놓쳐도 소리 기반 기능은 동작한다.
        if (
            audio.voice >= self.t.get("voice_activity_probability", 0.45)
            and audio.conversation >= 0.45
        ):
            return "conversation"
        keyboard_detected = audio.keyboard >= self.t.get("keyboard_activity_probability", 0.35)
        # 순간적인 책상 충격음은 TriggerEngine의 3초 지속 조건에서 걸러진다.
        if keyboard_detected:
            return "desk_work"
        if (
            audio.humming >= 0.55
            or audio.repetitive_tapping >= self.t.get("repetitive_tapping_probability", 0.55)
            or audio.music >= self.t.get("music_probability", 0.55)
        ):
            return "musical_activity"
        if visual.person_count == 0:
            return "away"
        return "present"
