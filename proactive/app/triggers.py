from __future__ import annotations

"""사건과 누적 상태를 실제 개입 후보인 Trigger로 변환합니다."""

from datetime import datetime
from typing import Any

from .models import Event, Observation, Trigger
from .state import TemporalState


class TriggerEngine:
    """config/default.json의 thresholds를 이용하는 규칙 기반 판단기."""
    def __init__(self, thresholds: dict[str, float]):
        self.t = thresholds

    def evaluate(self, observation: Observation, events: list[Event], state: TemporalState, memory: dict[str, Any]) -> list[Trigger]:
        """한 프레임에서 성립하는 모든 Trigger를 반환합니다.

        여기서는 행동을 결정하지 않습니다. 서로 충돌하는 Trigger의 우선순위와
        실제 발화 여부는 reasoning.py와 policy.py에서 처리합니다.
        """
        now = observation.timestamp
        kinds = {event.kind for event in events}
        result: list[Trigger] = []
        if "user_appeared" in kinds:
            result.append(Trigger("arrival", 0.75, ["사용자 등장 사건"]))

        # 충격음 분류 확률이 매우 높으면 낙상 여부를 단정하지 않고 즉시 안부만 묻는다.
        # 자세 급락과 후속 정지가 함께 보이면 아래의 possible_accident가 추가 검증한다.
        if observation.audio.impact >= self.t.get("loud_impact_probability", 0.70):
            result.append(Trigger(
                "loud_impact_check",
                observation.audio.impact,
                [f"매우 높은 충격음 확률 {observation.audio.impact:.2f}"],
                urgency=0.8,
            ))

        # 한숨은 피로를 확정할 수 없으므로 높은 확률일 때도 진단이 아닌 질문만 한다.
        if observation.audio.sigh >= self.t.get("sigh_probability", 0.65):
            result.append(Trigger(
                "possible_fatigue",
                observation.audio.sigh,
                [f"높은 한숨 소리 확률 {observation.audio.sigh:.2f}"],
            ))

        duration = state.duration(now)
        keyboard_ratio = state.recent_ratio("keyboard", self.t.get("work_confirmation_seconds", 20.0), now)
        if (
            state.activity == "desk_work"
            and duration >= self.t.get("work_confirmation_seconds", 20.0)
            and keyboard_ratio >= self.t.get("keyboard_activity_probability", 0.35)
            and not state.activity_question_asked
        ):
            result.append(Trigger(
                "possible_desk_work",
                0.7,
                [f"타이핑 활동 {duration:.0f}초 지속", f"최근 키보드 확률 {keyboard_ratio:.2f}"],
            ))

        if state.activity == "desk_work" and duration >= self.t["long_activity_seconds"]:
            result.append(Trigger("long_work", 0.82, [f"책상 작업 {duration / 60:.0f}분 지속"]))

        voice_ratio = state.recent_ratio("voice", 12, now)
        if voice_ratio >= self.t["conversation_voice_ratio"]:
            result.append(Trigger("do_not_disturb", 0.9, [f"최근 음성 비율 {voice_ratio:.2f}"]))

        if state.activity == "musical_activity" and duration >= self.t["musical_activity_seconds"]:
            result.append(Trigger("musical_behavior", 0.74, [f"음악적 행동 {duration:.0f}초 지속"]))

        impact_age = state.important_event_age("large_impact", now)
        drop_age = state.important_event_age("rapid_vertical_drop", now)
        still_seconds = self.t["still_after_impact_seconds"]
        # 충격 직후 곧바로 사고로 해석하지 않고, 설정된 시간 동안 반응이 적을 때만 확인한다.
        if impact_age is not None and still_seconds <= impact_age <= still_seconds + 12 and drop_age is not None and drop_age <= still_seconds + 12 and observation.visual.motion < 0.12:
            result.append(Trigger("possible_accident", 0.86, ["큰 충격음", "몸 위치 급락", "후속 움직임 적음"], urgency=0.9))

        schedule = self._imminent_schedule(memory, now)
        if schedule:
            minutes = (datetime.fromisoformat(schedule["start"]) - now).total_seconds() / 60
            result.append(Trigger("schedule_imminent", 0.8, [f"'{schedule['title']}'까지 {max(0, minutes):.0f}분"]))
        return result

    def _imminent_schedule(self, memory: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        """설정된 시간 창 안에 시작하는 첫 번째 유효 일정을 찾습니다."""
        for item in memory.get("schedules", []):
            try:
                minutes = (datetime.fromisoformat(item["start"]) - now).total_seconds() / 60
            except (KeyError, ValueError, TypeError):
                continue
            if 0 <= minutes <= self.t["schedule_imminent_minutes"]:
                return item
        return None
