from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List

from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS


EmotionScores = Dict[str, float]


def empty_emotion_scores() -> EmotionScores:
    # 일일/주간/월간 집계가 모두 같은 감정 축을 쓰도록 0점 사전을 공통으로 만든다.
    return {label: 0.0 for label in EMOTION_LABELS}


def normalize_emotion_scores(raw_scores: Dict[str, Any]) -> EmotionScores:
    # LLM이 반환한 점수를 float로 정리하고, 총합이 1이 되도록 정규화한다.
    # 이렇게 해 두면 일일 결과를 더해 주간/월간으로 올릴 때 비교가 쉬워진다.
    scores = empty_emotion_scores()
    for label in EMOTION_LABELS:
        value = raw_scores.get(label, 0.0)
        try:
            numeric_value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} 점수는 숫자여야 함.") from exc
        if numeric_value < 0.0:
            raise ValueError(f"{label} 점수는 음수일 수 없음.")
        scores[label] = numeric_value

    total_score = sum(scores.values())
    if total_score <= 0.0:
        raise ValueError("emotion_scores 총합은 0보다 커야 함.")

    return {label: scores[label] / total_score for label in EMOTION_LABELS}


def extract_top_emotions(scores: EmotionScores, top_k: int = 2) -> List[Dict[str, float | str]]:
    # 상위 감정은 항상 2개만 쓰되, 0점 감정은 제외한다.
    ordered_items = sorted(
        scores.items(),
        key=lambda item: (-item[1], EMOTION_LABELS.index(item[0])),
    )
    positive_items = [item for item in ordered_items if item[1] > 0.0]
    return [
        {"label": label, "score": round(score, 4)}
        for label, score in positive_items[:top_k]
    ]


def is_mixed_emotion_state(top_emotions: List[Dict[str, float | str]]) -> bool:
    # 상위 2개 감정 점수 차가 거의 없으면 특정 감정으로 쏠리지 않은 혼합 상태로 본다.
    if len(top_emotions) < 2:
        return False
    first_score = float(top_emotions[0]["score"])
    second_score = float(top_emotions[1]["score"])
    return abs(first_score - second_score) <= 0.1


@dataclass(slots=True)
class WeeklyActionRecommendation:
    # 주간 리포트에서 사용자에게 보여 줄 행동 추천 1개를 표현한다.
    action: str
    tone: str
    reason: str

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "WeeklyActionRecommendation":
        action = str(payload.get("action", "")).strip()
        tone = str(payload.get("tone", "")).strip()
        reason = str(payload.get("reason", "")).strip()
        if not action or not tone or not reason:
            raise ValueError("주간 행동 추천에는 action, tone, reason이 모두 필요함.")
        return cls(action=action, tone=tone, reason=reason)

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


@dataclass(slots=True)
class DailyEmotionAnalysisResult:
    # 하루 전사문 하나를 읽고 만든 감정 분석 결과다.
    period: str
    date: str
    summary: str
    emotion_description: str
    emotional_flow: str
    confidence: float
    evidence: List[str]
    emotion_scores: EmotionScores
    top_emotions: List[Dict[str, float | str]]
    is_mixed: bool

    @classmethod
    def from_llm_dict(cls, payload: Dict[str, Any], record_date: str) -> "DailyEmotionAnalysisResult":
        summary = str(payload.get("summary", "")).strip()
        emotion_description = str(payload.get("emotion_description", "")).strip()
        emotional_flow = str(payload.get("emotional_flow", "")).strip()
        confidence_raw = payload.get("confidence")

        evidence_payload = payload.get("evidence", [])
        if not isinstance(evidence_payload, list):
            raise ValueError("evidence는 문자열 배열이어야 함.")
        evidence = [str(item).strip() for item in evidence_payload if str(item).strip()]

        emotion_scores_payload = payload.get("emotion_scores", {})
        if not isinstance(emotion_scores_payload, dict):
            raise ValueError("emotion_scores는 감정별 점수 딕셔너리여야 함.")
        emotion_scores = normalize_emotion_scores(emotion_scores_payload)
        top_emotions = extract_top_emotions(emotion_scores)

        if not summary:
            raise ValueError("summary가 비어 있음.")
        if not emotion_description:
            raise ValueError("emotion_description이 비어 있음.")
        if not emotional_flow:
            raise ValueError("emotional_flow가 비어 있음.")
        try:
            confidence = float(confidence_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("confidence는 0 이상 1 이하의 실수여야 함.") from exc
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence는 0 이상 1 이하의 실수여야 함.")
        if len(evidence) < 1:
            raise ValueError("evidence는 최소 1개 이상 필요함.")

        return cls(
            period="daily",
            date=record_date,
            summary=summary,
            emotion_description=emotion_description,
            emotional_flow=emotional_flow,
            confidence=confidence,
            evidence=evidence,
            emotion_scores=emotion_scores,
            top_emotions=top_emotions,
            is_mixed=is_mixed_emotion_state(top_emotions),
        )

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "DailyEmotionAnalysisResult":
        # 저장된 daily 결과를 다시 읽어 주간 집계에 올릴 때 사용한다.
        record_date = str(payload.get("date", "")).strip()
        if not record_date:
            raise ValueError("daily 결과에는 date가 필요함.")
        payload_for_llm = {
            "summary": payload.get("summary"),
            "emotion_description": payload.get("emotion_description"),
            "emotional_flow": payload.get("emotional_flow"),
            "confidence": payload.get("confidence"),
            "evidence": payload.get("evidence"),
            "emotion_scores": payload.get("emotion_scores"),
        }
        result = cls.from_llm_dict(payload_for_llm, record_date=record_date)
        return result

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period": self.period,
            "date": self.date,
            "summary": self.summary,
            "emotion_description": self.emotion_description,
            "emotional_flow": self.emotional_flow,
            "confidence": self.confidence,
            "evidence": self.evidence,
            "emotion_scores": {label: round(score, 4) for label, score in self.emotion_scores.items()},
            "top_emotions": self.top_emotions,
            "is_mixed": self.is_mixed,
        }


@dataclass(slots=True)
class WeeklyReportResult:
    # 7일치 daily 결과를 모아 만든 주간 행동 추천 리포트다.
    period: str
    week_start: str
    week_end: str
    emotion_totals: EmotionScores
    top_emotions: List[Dict[str, float | str]]
    is_mixed: bool
    total_days: int
    daily_summaries: List[Dict[str, Any]]
    summary: str
    weekly_emotion_overview: str
    confidence: float
    actions: List[WeeklyActionRecommendation]

    @classmethod
    def from_llm_dict(
        cls,
        payload: Dict[str, Any],
        *,
        week_start: str,
        week_end: str,
        emotion_totals: EmotionScores,
        top_emotions: List[Dict[str, float | str]],
        is_mixed: bool,
        total_days: int,
        daily_summaries: List[Dict[str, Any]],
    ) -> "WeeklyReportResult":
        summary = str(payload.get("summary", "")).strip()
        weekly_emotion_overview = str(payload.get("weekly_emotion_overview", "")).strip()
        confidence_raw = payload.get("confidence")
        actions_payload = payload.get("actions", [])

        if not isinstance(actions_payload, list):
            raise ValueError("actions는 배열이어야 함.")
        actions = [WeeklyActionRecommendation.from_dict(item) for item in actions_payload]

        try:
            confidence = float(confidence_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("confidence는 0 이상 1 이하의 실수여야 함.") from exc
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence는 0 이상 1 이하의 실수여야 함.")
        if not summary or not weekly_emotion_overview:
            raise ValueError("주간 리포트의 summary와 weekly_emotion_overview가 모두 필요함.")
        if len(actions) != 2:
            raise ValueError("주간 행동 추천은 정확히 2개여야 함.")

        return cls(
            period="weekly",
            week_start=week_start,
            week_end=week_end,
            emotion_totals=emotion_totals,
            top_emotions=top_emotions,
            is_mixed=is_mixed,
            total_days=total_days,
            daily_summaries=daily_summaries,
            summary=summary,
            weekly_emotion_overview=weekly_emotion_overview,
            confidence=confidence,
            actions=actions,
        )

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "WeeklyReportResult":
        week_start = str(payload.get("week_start", "")).strip()
        week_end = str(payload.get("week_end", "")).strip()
        if not week_start or not week_end:
            raise ValueError("weekly 결과에는 week_start와 week_end가 필요함.")

        emotion_totals_payload = payload.get("emotion_totals", {})
        if not isinstance(emotion_totals_payload, dict):
            raise ValueError("weekly 결과의 emotion_totals는 딕셔너리여야 함.")
        emotion_totals = empty_emotion_scores()
        for label in EMOTION_LABELS:
            emotion_totals[label] = float(emotion_totals_payload.get(label, 0.0))

        top_emotions = payload.get("top_emotions", extract_top_emotions(emotion_totals))
        daily_summaries = payload.get("daily_summaries", [])
        if not isinstance(daily_summaries, list):
            raise ValueError("daily_summaries는 배열이어야 함.")

        return cls.from_llm_dict(
            {
                "summary": payload.get("summary"),
                "weekly_emotion_overview": payload.get("weekly_emotion_overview"),
                "confidence": payload.get("confidence"),
                "actions": payload.get("actions"),
            },
            week_start=week_start,
            week_end=week_end,
            emotion_totals=emotion_totals,
            top_emotions=top_emotions,
            is_mixed=bool(payload.get("is_mixed", is_mixed_emotion_state(top_emotions))),
            total_days=int(payload.get("total_days", len(daily_summaries))),
            daily_summaries=daily_summaries,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period": self.period,
            "week_start": self.week_start,
            "week_end": self.week_end,
            "emotion_totals": {label: round(score, 4) for label, score in self.emotion_totals.items()},
            "top_emotions": self.top_emotions,
            "is_mixed": self.is_mixed,
            "total_days": self.total_days,
            "daily_summaries": self.daily_summaries,
            "summary": self.summary,
            "weekly_emotion_overview": self.weekly_emotion_overview,
            "confidence": self.confidence,
            "actions": [action.to_dict() for action in self.actions],
        }


@dataclass(slots=True)
class MonthlyReflectionResult:
    # 4주치 weekly 결과를 모아 만든 월간 보고/회고 리포트다.
    period: str
    month: str
    emotion_totals: EmotionScores
    top_emotions: List[Dict[str, float | str]]
    is_mixed: bool
    total_weeks: int
    weekly_summaries: List[Dict[str, Any]]
    summary: str
    emotion_overview: str
    retrospective: str
    confidence: float

    @classmethod
    def from_llm_dict(
        cls,
        payload: Dict[str, Any],
        *,
        month: str,
        emotion_totals: EmotionScores,
        top_emotions: List[Dict[str, float | str]],
        is_mixed: bool,
        total_weeks: int,
        weekly_summaries: List[Dict[str, Any]],
    ) -> "MonthlyReflectionResult":
        summary = str(payload.get("summary", "")).strip()
        emotion_overview = str(payload.get("emotion_overview", "")).strip()
        retrospective = str(payload.get("retrospective", "")).strip()
        confidence_raw = payload.get("confidence")

        try:
            confidence = float(confidence_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("confidence는 0 이상 1 이하의 실수여야 함.") from exc
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence는 0 이상 1 이하의 실수여야 함.")
        if not summary or not emotion_overview or not retrospective:
            raise ValueError("월간 리포트의 summary, emotion_overview, retrospective가 모두 필요함.")

        return cls(
            period="monthly",
            month=month,
            emotion_totals=emotion_totals,
            top_emotions=top_emotions,
            is_mixed=is_mixed,
            total_weeks=total_weeks,
            weekly_summaries=weekly_summaries,
            summary=summary,
            emotion_overview=emotion_overview,
            retrospective=retrospective,
            confidence=confidence,
        )

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "MonthlyReflectionResult":
        month = str(payload.get("month", "")).strip()
        if not month:
            raise ValueError("monthly 결과에는 month가 필요함.")

        emotion_totals_payload = payload.get("emotion_totals", {})
        if not isinstance(emotion_totals_payload, dict):
            raise ValueError("monthly 결과의 emotion_totals는 딕셔너리여야 함.")
        emotion_totals = empty_emotion_scores()
        for label in EMOTION_LABELS:
            emotion_totals[label] = float(emotion_totals_payload.get(label, 0.0))

        top_emotions = payload.get("top_emotions", extract_top_emotions(emotion_totals))
        weekly_summaries = payload.get("weekly_summaries", [])
        if not isinstance(weekly_summaries, list):
            raise ValueError("weekly_summaries는 배열이어야 함.")

        return cls.from_llm_dict(
            {
                "summary": payload.get("summary"),
                "emotion_overview": payload.get("emotion_overview"),
                "retrospective": payload.get("retrospective"),
                "confidence": payload.get("confidence"),
            },
            month=month,
            emotion_totals=emotion_totals,
            top_emotions=top_emotions,
            is_mixed=bool(payload.get("is_mixed", is_mixed_emotion_state(top_emotions))),
            total_weeks=int(payload.get("total_weeks", len(weekly_summaries))),
            weekly_summaries=weekly_summaries,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period": self.period,
            "month": self.month,
            "emotion_totals": {label: round(score, 4) for label, score in self.emotion_totals.items()},
            "top_emotions": self.top_emotions,
            "is_mixed": self.is_mixed,
            "total_weeks": self.total_weeks,
            "weekly_summaries": self.weekly_summaries,
            "summary": self.summary,
            "emotion_overview": self.emotion_overview,
            "retrospective": self.retrospective,
            "confidence": self.confidence,
        }
