from __future__ import annotations

from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS
from emotion_anal.llm_pipeline.schemas import (
    DailyEmotionAnalysisResult,
    EmotionScores,
    WeeklyReportResult,
    empty_emotion_scores,
    extract_top_emotions,
    is_mixed_emotion_state,
)


def merge_emotion_scores(score_sources: list[EmotionScores]) -> EmotionScores:
    # 일일 또는 주간 점수를 같은 감정 축 기준으로 합산한다.
    merged_scores = empty_emotion_scores()
    for scores in score_sources:
        for label in EMOTION_LABELS:
            merged_scores[label] += float(scores.get(label, 0.0))
    return merged_scores


def build_weekly_aggregate(
    daily_results: list[DailyEmotionAnalysisResult],
    *,
    week_start: str,
    week_end: str,
) -> dict:
    # 7일치 daily 결과를 합산해 주간 리포트 생성에 필요한 입력을 만든다.
    emotion_totals = merge_emotion_scores([result.emotion_scores for result in daily_results])
    top_emotions = extract_top_emotions(emotion_totals)

    daily_summaries = [
        {
            "date": result.date,
            "summary": result.summary,
            "emotion_description": result.emotion_description,
            "emotional_flow": result.emotional_flow,
            "top_emotions": result.top_emotions,
            "confidence": result.confidence,
        }
        for result in daily_results
    ]

    return {
        "period": "weekly",
        "week_start": week_start,
        "week_end": week_end,
        "emotion_totals": emotion_totals,
        "top_emotions": top_emotions,
        "is_mixed": is_mixed_emotion_state(top_emotions),
        "total_days": len(daily_results),
        "daily_summaries": daily_summaries,
    }


def build_monthly_aggregate(
    weekly_results: list[WeeklyReportResult],
    *,
    month: str,
) -> dict:
    # 4주치 weekly 결과를 합산해 월간 보고/회고 생성에 필요한 입력을 만든다.
    emotion_totals = merge_emotion_scores([result.emotion_totals for result in weekly_results])
    top_emotions = extract_top_emotions(emotion_totals)

    weekly_summaries = [
        {
            "week_start": result.week_start,
            "week_end": result.week_end,
            "summary": result.summary,
            "weekly_emotion_overview": result.weekly_emotion_overview,
            "top_emotions": result.top_emotions,
            "confidence": result.confidence,
        }
        for result in weekly_results
    ]

    return {
        "period": "monthly",
        "month": month,
        "emotion_totals": emotion_totals,
        "top_emotions": top_emotions,
        "is_mixed": is_mixed_emotion_state(top_emotions),
        "total_weeks": len(weekly_results),
        "weekly_summaries": weekly_summaries,
    }
