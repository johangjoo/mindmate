from __future__ import annotations

import json
from datetime import date
from datetime import datetime
from datetime import timedelta

from emotion_anal.llm_pipeline.aggregation import build_weekly_aggregate
from emotion_anal.llm_pipeline.client import LLMConfig, OpenAICompatibleClient
from emotion_anal.llm_pipeline.memory_client import MemoryServerClient, resolve_memory_server_config
from emotion_anal.llm_pipeline.preprocess import normalize_transcript
from emotion_anal.llm_pipeline.prompts import (
    DAILY_SYSTEM_PROMPT,
    WEEKLY_SYSTEM_PROMPT,
    build_daily_user_prompt,
    build_weekly_user_prompt,
)
from emotion_anal.llm_pipeline.schemas import (
    DailyEmotionAnalysisResult,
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


def build_week_period_key(date_string: str) -> str:
    # day 키는 YYYY-MM-DD를 그대로 쓰고, week 키는 ISO week 형식으로 만든다.
    parsed_date = datetime.strptime(date_string, "%Y-%m-%d").date()
    iso_year, iso_week, _ = parsed_date.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def _parse_period_key(period_key: str) -> date:
    try:
        return datetime.strptime(period_key, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"period_key 날짜 형식이 잘못됨: {period_key}") from exc


def _validate_weekly_inputs(
    daily_results: list[DailyEmotionAnalysisResult],
    *,
    week_start: str | None,
    week_end: str | None,
) -> tuple[str, str]:
    if len(daily_results) != 7:
        raise ValueError("weekly 리포트에는 정확히 7개의 daily 결과가 필요함.")

    parsed_dates = sorted(_parse_period_key(result.period_key) for result in daily_results)
    if len(set(parsed_dates)) != 7:
        raise ValueError("weekly 리포트에는 중복되지 않은 7일치 daily 결과가 필요함.")

    resolved_week_start = week_start or parsed_dates[0].isoformat()
    expected_start = _parse_period_key(resolved_week_start)
    expected_end = expected_start + timedelta(days=6)
    resolved_week_end = week_end or expected_end.isoformat()

    if _parse_period_key(resolved_week_end) != expected_end:
        raise ValueError("week_end는 week_start 기준 7일 범위의 마지막 날짜여야 함.")

    expected_dates = [expected_start + timedelta(days=offset) for offset in range(7)]
    if parsed_dates != expected_dates:
        raise ValueError("weekly 리포트 입력은 연속된 정확한 7일치 daily 결과여야 함.")

    return resolved_week_start, resolved_week_end


def analyze_daily_transcript(raw_text: str, *, record_date: str | None = None) -> DailyEmotionAnalysisResult:
    # daily 모드는 전사문 하나에서 저장용 요약과 감정 개요를 만든다.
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
    return DailyEmotionAnalysisResult.from_llm_dict(payload, period_key=resolved_date)


def analyze_daily_transcript_from_server(
    *,
    interaction_date: str,
    server_base_url: str | None = None,
    user_id: str | None = None,
) -> DailyEmotionAnalysisResult:
    # 서버에 저장된 하루 전사문을 읽어와 daily 분석으로 바로 넘긴다.
    server_client = MemoryServerClient(
        resolve_memory_server_config(
            server_base_url=server_base_url,
            user_id=user_id,
        )
    )
    raw_text = server_client.fetch_interaction_text(interaction_date=interaction_date)
    return analyze_daily_transcript(raw_text, record_date=interaction_date)


def save_emotion_analysis_to_server(
    result: DailyEmotionAnalysisResult | WeeklyReportResult,
    *,
    server_base_url: str | None = None,
    user_id: str | None = None,
) -> dict[str, object]:
    # day/week 결과를 서버 emotion-analyses 저장 API 형식으로 전송한다.
    server_client = MemoryServerClient(
        resolve_memory_server_config(
            server_base_url=server_base_url,
            user_id=user_id,
        )
    )
    return server_client.create_emotion_analysis(
        period_type=result.period_type,
        period_key=result.period_key,
        summary=result.summary,
        emotion_overview=result.emotion_overview,
        actions=result.actions,
    )


def generate_weekly_report(
    daily_results: list[DailyEmotionAnalysisResult],
    *,
    week_start: str | None = None,
    week_end: str | None = None,
) -> WeeklyReportResult:
    # weekly 모드는 daily 결과 목록을 바탕으로 행동 추천을 생성한다.
    if not daily_results:
        raise ValueError("weekly 리포트에는 최소 1개 이상의 daily 결과가 필요함.")

    sorted_results = sorted(daily_results, key=lambda item: item.period_key)
    resolved_week_start, _ = _validate_weekly_inputs(
        sorted_results,
        week_start=week_start,
        week_end=week_end,
    )
    weekly_period_key = build_week_period_key(resolved_week_start)
    weekly_payload = build_weekly_aggregate(
        sorted_results,
        period_key=weekly_period_key,
    )

    llm_output = _call_llm_and_parse(
        [
            {"role": "system", "content": WEEKLY_SYSTEM_PROMPT},
            {"role": "user", "content": build_weekly_user_prompt(weekly_payload)},
        ]
    )

    return WeeklyReportResult.from_llm_dict(
        llm_output,
        period_key=weekly_period_key,
    )


def analyze_transcript(raw_text: str) -> DailyEmotionAnalysisResult:
    # 기존 단일 분석 진입점 이름을 유지해 하위 호환성을 남긴다.
    return analyze_daily_transcript(raw_text)
