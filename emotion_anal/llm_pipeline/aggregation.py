from __future__ import annotations

from emotion_anal.llm_pipeline.schemas import DailyEmotionAnalysisResult


def build_weekly_aggregate(
    daily_results: list[DailyEmotionAnalysisResult],
    *,
    period_key: str,
) -> dict:
    # 7일치 daily 결과를 주간 리포트 생성용 입력으로 묶는다.
    daily_summaries = [
        {
            "period_key": result.period_key,
            "summary": result.summary,
            "emotion_overview": result.emotion_overview,
        }
        for result in daily_results
    ]

    return {
        "period_type": "week",
        "period_key": period_key,
        "total_days": len(daily_results),
        "daily_summaries": daily_summaries,
    }
