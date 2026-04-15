from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


def _require_non_empty_string(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name}는 문자열이어야 함.")

    normalized_value = value.strip()
    if not normalized_value:
        raise ValueError(f"{field_name}가 비어 있음.")
    return normalized_value


def _require_period_type(value: Any, *, expected: str) -> None:
    if value is None:
        return
    if value != expected:
        raise ValueError(f"period_type은 {expected}여야 함.")


def _validate_weekly_actions(actions: str) -> str:
    action_items = [item.strip() for item in actions.split(",") if item.strip()]
    if len(action_items) != 2:
        raise ValueError("week 결과의 actions는 쉼표로 구분된 행동 추천 2개여야 함.")
    return ", ".join(action_items)


@dataclass(slots=True)
class DailyEmotionAnalysisResult:
    # 하루 전사문 하나를 읽고 만든 감정 분석 결과다.
    period_type: str
    period_key: str
    summary: str
    emotion_overview: str
    actions: None

    @classmethod
    def from_llm_dict(cls, payload: Dict[str, Any], *, period_key: str) -> "DailyEmotionAnalysisResult":
        summary = _require_non_empty_string(payload.get("summary"), field_name="summary")
        emotion_overview = _require_non_empty_string(
            payload.get("emotion_overview"),
            field_name="emotion_overview",
        )
        actions = payload.get("actions")

        if actions not in (None, [], ""):
            raise ValueError("day 결과의 actions는 null 또는 빈값이어야 함.")

        return cls(
            period_type="day",
            period_key=period_key,
            summary=summary,
            emotion_overview=emotion_overview,
            actions=None,
        )

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "DailyEmotionAnalysisResult":
        _require_period_type(payload.get("period_type"), expected="day")
        period_key = _require_non_empty_string(payload.get("period_key"), field_name="period_key")
        return cls.from_llm_dict(
            {
                "summary": payload.get("summary"),
                "emotion_overview": payload.get("emotion_overview"),
                "actions": payload.get("actions"),
            },
            period_key=period_key,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period_type": self.period_type,
            "period_key": self.period_key,
            "summary": self.summary,
            "emotion_overview": self.emotion_overview,
            "actions": None,
        }


@dataclass(slots=True)
class WeeklyReportResult:
    # 7일치 daily 결과를 모아 만든 주간 행동 추천 리포트다.
    period_type: str
    period_key: str
    summary: str
    emotion_overview: str
    actions: str

    @classmethod
    def from_llm_dict(
        cls,
        payload: Dict[str, Any],
        *,
        period_key: str,
    ) -> "WeeklyReportResult":
        summary = _require_non_empty_string(payload.get("summary"), field_name="summary")
        emotion_overview = _require_non_empty_string(
            payload.get("emotion_overview"),
            field_name="emotion_overview",
        )
        actions = _validate_weekly_actions(
            _require_non_empty_string(payload.get("actions"), field_name="actions")
        )

        return cls(
            period_type="week",
            period_key=period_key,
            summary=summary,
            emotion_overview=emotion_overview,
            actions=actions,
        )

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "WeeklyReportResult":
        _require_period_type(payload.get("period_type"), expected="week")
        period_key = _require_non_empty_string(payload.get("period_key"), field_name="period_key")
        return cls.from_llm_dict(
            {
                "summary": payload.get("summary"),
                "emotion_overview": payload.get("emotion_overview"),
                "actions": payload.get("actions"),
            },
            period_key=period_key,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period_type": self.period_type,
            "period_key": self.period_key,
            "summary": self.summary,
            "emotion_overview": self.emotion_overview,
            "actions": self.actions,
        }
