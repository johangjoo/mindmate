from __future__ import annotations

"""상황을 실제 행동으로 바꾸되 방해·반복·사용자 선호를 제한합니다."""

from datetime import datetime
from typing import Any

from .models import ActionType, Decision, Situation, Trigger
from .state import TemporalState


class InterventionPolicy:
    """판단 정확도와 사용자 경험을 보호하는 마지막 안전 계층."""
    def __init__(self, cooldown_seconds: float):
        self.cooldown_seconds = cooldown_seconds

    def decide(self, situation: Situation, triggers: list[Trigger], state: TemporalState, memory: dict[str, Any], now: datetime) -> Decision:
        """개입 금지 조건을 먼저 확인한 뒤 최종 행동과 문장을 반환합니다.

        조건의 순서가 정책 우선순위입니다. 특히 사고 확인보다 방해 금지 규칙이
        앞서지 않도록 possible_accident 예외를 유지해야 현재 안전 동작이 보존됩니다.
        """
        if not triggers:
            return Decision(ActionType.WAIT, "개입할 만한 Trigger가 없음")
        safety_checks = {"loud_impact_check", "possible_accident"}
        if any(item.kind == "do_not_disturb" for item in triggers) and situation.trigger_kind not in safety_checks:
            return Decision(ActionType.WAIT, "대화 가능성이 높아 방해하지 않음")
        if situation.confidence < 0.62:
            return Decision(ActionType.OBSERVE, "확신도가 낮아 추가 관찰")
        intervention_key = "impact_safety" if situation.trigger_kind in safety_checks else situation.trigger_kind
        last_time = state.intervention_times.get(intervention_key)
        if last_time is not None and (now - last_time).total_seconds() < self.cooldown_seconds:
            return Decision(ActionType.WAIT, "동일 개입의 cooldown이 지나지 않음")

        # 사용자에게 실제로 전달되는 문장은 여기에서 수정할 수 있습니다.
        utterances = {
            "possible_desk_work": "지금 타이핑하고 계신 것 같은데, 작업 중인가요?",
            "long_work": "오래 작업했는데, 잠깐 쉬는 게 어때?",
            "possible_fatigue": "조금 피곤하신가요?",
            # 흥얼거림이나 음악 후보만으로 사용자의 의도를 단정하지 않고,
            # 부담 없이 현재 듣는 음악을 확인하는 질문으로 시작한다.
            "musical_behavior": "음악 관련 작업을 하고 계신가요?",
            "loud_impact_check": "방금 큰 소리가 났는데, 괜찮으신가요?",
            "possible_accident": "방금 큰 소리가 났는데, 괜찮으신가요?",
            "schedule_imminent": "곧 일정이 있는데, 준비는 괜찮아?",
        }
        action = situation.candidate_action
        if situation.trigger_kind == "arrival" and not memory.get("preferences", {}).get("allow_greetings", True):
            action = ActionType.WAIT
        if situation.trigger_kind == "long_work" and not memory.get("preferences", {}).get("allow_break_reminders", True):
            return Decision(ActionType.WAIT, "사용자가 휴식 알림을 비활성화함")
        utterance = None
        if action in (ActionType.ASK, ActionType.SPEAK, ActionType.ALERT):
            utterance = utterances.get(situation.trigger_kind)
            state.last_intervention_at = now
            state.last_intervention_key = intervention_key
            state.intervention_times[intervention_key] = now
        if action == ActionType.ASK and situation.trigger_kind == "possible_desk_work":
            state.activity_question_asked = True
        return Decision(action, "확신도·긴급성·방해 여부·반복 제한을 통과", utterance)
