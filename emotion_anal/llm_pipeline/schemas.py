from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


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
        summary = str(payload.get("summary", "")).strip()
        emotion_overview = str(payload.get("emotion_overview", "")).strip()
        actions = payload.get("actions")

        if not summary:
            raise ValueError("summary가 비어 있음.")
        if not emotion_overview:
            raise ValueError("emotion_overview가 비어 있음.")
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
        period_key = str(payload.get("period_key", "")).strip()
        if not period_key:
            raise ValueError("day 결과에는 period_key가 필요함.")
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
        summary = str(payload.get("summary", "")).strip()
        emotion_overview = str(payload.get("emotion_overview", "")).strip()
        actions = str(payload.get("actions", "")).strip()

        if not summary:
            raise ValueError("summary가 비어 있음.")
        if not emotion_overview:
            raise ValueError("emotion_overview가 비어 있음.")
        if not actions:
            raise ValueError("week 결과의 actions가 비어 있음.")

        return cls(
            period_type="week",
            period_key=period_key,
            summary=summary,
            emotion_overview=emotion_overview,
            actions=actions,
        )

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "WeeklyReportResult":
        period_key = str(payload.get("period_key", "")).strip()
        if not period_key:
            raise ValueError("week 결과에는 period_key가 필요함.")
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
