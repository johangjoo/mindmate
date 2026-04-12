from __future__ import annotations

import json
from datetime import date

from emotion_anal.llm_pipeline.aggregation import build_monthly_aggregate, build_weekly_aggregate
from emotion_anal.llm_pipeline.client import LLMConfig, OpenAICompatibleClient
from emotion_anal.llm_pipeline.preprocess import normalize_transcript
from emotion_anal.llm_pipeline.prompts import (
    DAILY_SYSTEM_PROMPT,
    MONTHLY_SYSTEM_PROMPT,
    WEEKLY_SYSTEM_PROMPT,
    build_daily_user_prompt,
    build_monthly_user_prompt,
    build_weekly_user_prompt,
)
from emotion_anal.llm_pipeline.schemas import (
    DailyEmotionAnalysisResult,
    MonthlyReflectionResult,
    WeeklyReportResult,
)


def _call_llm_and_parse(messages: list[dict[str, str]]) -> dict:
    # 모든 모드가 같은 LLM 클라이언트를 쓰므로 공통 호출 함수를 둔다.
    config = LLMConfig.from_env()
    client = OpenAICompatibleClient(config)
    content = client.create_chat_completion(messages)

    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"LLM 응답이 JSON 형식이 아님: {content}") from exc


def analyze_daily_transcript(raw_text: str, *, record_date: str | None = None) -> DailyEmotionAnalysisResult:
    # daily 모드는 전사문 하나에서 서술형 감정 분석과 감정 점수 분포를 만든다.
    normalized_text = normalize_transcript(raw_text)
    if not normalized_text:
        raise ValueError("분석할 전사문이 비어 있음.")

    resolved_date = record_date or date.today().isoformat()
    payload = _call_llm_and_parse(
        [
            {"role": "system", "content": DAILY_SYSTEM_PROMPT},
            {"role": "user", "content": build_daily_user_prompt(normalized_text)},
        ]
    )
    return DailyEmotionAnalysisResult.from_llm_dict(payload, record_date=resolved_date)


def generate_weekly_report(
    daily_results: list[DailyEmotionAnalysisResult],
    *,
    week_start: str | None = None,
    week_end: str | None = None,
) -> WeeklyReportResult:
    # weekly 모드는 daily 결과를 합산한 뒤, 그 집계 결과를 바탕으로 행동 추천을 생성한다.
    if not daily_results:
        raise ValueError("weekly 리포트에는 최소 1개 이상의 daily 결과가 필요함.")

    sorted_results = sorted(daily_results, key=lambda item: item.date)
    resolved_week_start = week_start or sorted_results[0].date
    resolved_week_end = week_end or sorted_results[-1].date
    weekly_payload = build_weekly_aggregate(
        sorted_results,
        week_start=resolved_week_start,
        week_end=resolved_week_end,
    )

    llm_output = _call_llm_and_parse(
        [
            {"role": "system", "content": WEEKLY_SYSTEM_PROMPT},
            {"role": "user", "content": build_weekly_user_prompt(weekly_payload)},
        ]
    )

    return WeeklyReportResult.from_llm_dict(
        llm_output,
        week_start=resolved_week_start,
        week_end=resolved_week_end,
        emotion_totals=weekly_payload["emotion_totals"],
        top_emotions=weekly_payload["top_emotions"],
        is_mixed=weekly_payload["is_mixed"],
        total_days=weekly_payload["total_days"],
        daily_summaries=weekly_payload["daily_summaries"],
    )


def generate_monthly_reflection(
    weekly_results: list[WeeklyReportResult],
    *,
    month: str | None = None,
) -> MonthlyReflectionResult:
    # monthly 모드는 weekly 결과를 합산해 감정 보고와 회고 문장을 생성한다.
    if not weekly_results:
        raise ValueError("monthly 리포트에는 최소 1개 이상의 weekly 결과가 필요함.")

    sorted_results = sorted(weekly_results, key=lambda item: item.week_start)
    resolved_month = month or sorted_results[-1].week_end[:7]
    monthly_payload = build_monthly_aggregate(sorted_results, month=resolved_month)

    llm_output = _call_llm_and_parse(
        [
            {"role": "system", "content": MONTHLY_SYSTEM_PROMPT},
            {"role": "user", "content": build_monthly_user_prompt(monthly_payload)},
        ]
    )

    return MonthlyReflectionResult.from_llm_dict(
        llm_output,
        month=resolved_month,
        emotion_totals=monthly_payload["emotion_totals"],
        top_emotions=monthly_payload["top_emotions"],
        is_mixed=monthly_payload["is_mixed"],
        total_weeks=monthly_payload["total_weeks"],
        weekly_summaries=monthly_payload["weekly_summaries"],
    )


def analyze_transcript(raw_text: str) -> DailyEmotionAnalysisResult:
    # 기존 단일 분석 진입점 이름을 유지해 하위 호환성을 남긴다.
    return analyze_daily_transcript(raw_text)
