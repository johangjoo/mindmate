from __future__ import annotations

"""Trigger를 설명 가능한 하나의 Situation으로 정리합니다."""

from .models import ActionType, Situation, Trigger


class SituationComposer:
    """관찰된 근거만 조합하며, 센서가 보지 못한 세부 행동은 추측하지 않는다."""

    def compose(self, triggers: list[Trigger]) -> Situation:
        """긴급도, 확신도 순으로 대표 Trigger를 고르고 설명을 붙입니다.

        새로운 Trigger를 triggers.py에 추가했다면 이 mapping에도 같은 key를
        반드시 추가해야 합니다. 그렇지 않으면 실시간 처리 중 KeyError가 발생합니다.
        """
        if not triggers:
            return Situation("특별한 변화가 없어 관찰을 계속합니다.", [], 0.5, [], 0.1, ActionType.WAIT)
        trigger = max(triggers, key=lambda item: (item.urgency, item.confidence))
        # 값 순서: 사용자에게 설명할 상황, 후보 행동, 도움 가능성, 불확실성.
        mapping = {
            "arrival": ("사용자가 공간에 들어온 것으로 보입니다.", ActionType.NONVERBAL, 0.25, []),
            "possible_desk_work": ("타이핑이 지속되어 사용자가 작업 중일 가능성이 있습니다.", ActionType.ASK, 0.55, ["짧은 메시지 작성이나 검색일 수 있음"]),
            "long_work": ("사용자가 책상에서 장시간 작업 중일 가능성이 있습니다.", ActionType.SPEAK, 0.65, ["실제 작업 내용은 확인할 수 없음"]),
            "do_not_disturb": ("다른 사람과 대화하거나 통화 중일 가능성이 높습니다.", ActionType.WAIT, 0.1, ["통화와 대면 대화는 구분하지 못함"]),
            "possible_fatigue": ("한숨 후보음이 감지되어 피로 가능성이 있습니다.", ActionType.ASK, 0.6, ["피로를 진단할 수 없음", "일반 호흡을 한숨으로 분류했을 수 있음"]),
            "musical_behavior": ("흥얼거림 또는 반복 타격이 지속되어 음악적 행동일 가능성이 있습니다.", ActionType.ASK, 0.45, ["우연한 반복음일 수 있음"]),
            "loud_impact_check": ("매우 높은 확률의 충격음이 감지되어 안전 확인이 필요할 수 있습니다.", ActionType.ALERT, 0.8, ["문 닫힘이나 물체 낙하일 수 있음"]),
            "possible_accident": ("충격음과 급격한 위치 변화 뒤 움직임이 적어 안전 확인이 필요할 수 있습니다.", ActionType.ALERT, 0.9, ["물체 낙하나 카메라 밖 이동일 수 있음"]),
            "schedule_imminent": ("가까운 일정이 있어 준비 여부를 확인할 시점일 수 있습니다.", ActionType.ASK, 0.62, ["현재 행동이 일정 준비인지는 확인할 수 없음"]),
        }
        description, action, help_likelihood, uncertainty = mapping[trigger.kind]
        return Situation(description, trigger.evidence, trigger.confidence, uncertainty, help_likelihood, action, trigger.kind)
