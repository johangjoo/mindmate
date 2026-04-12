from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Dict, Iterable, List, Sequence

from emotion_anal.classifier_pipeline.model.architectures.emotion_labels import EMOTION_LABELS


EmotionCounts = Dict[str, int]
SentenceEmotionRecord = Dict[str, str]
EmotionAggregate = Dict[str, object]

# 감정 count 딕셔너리를 모든 라벨 0값으로 초기화한다.
def empty_emotion_counts() -> EmotionCounts:
    # 집계 결과는 항상 전체 감정 라벨을 같은 순서로 유지한다.
    return {label: 0 for label in EMOTION_LABELS}

# date 객체를 집계 저장용 문자열 형태로 통일한다.
def _normalize_date(value: str | date) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return value

# 집계 과정에서 허용된 감정 라벨만 들어오도록 검증한다.
def _validate_emotion_label(emotion: str) -> None:
    if emotion not in EMOTION_LABELS:
        raise ValueError(f"정의되지 않은 감정 라벨임: {emotion}")

# 여러 집계 결과의 감정 count를 하나로 합친다.
def merge_emotion_counts(count_sources: Iterable[EmotionCounts]) -> EmotionCounts:
    # 일간 -> 주간, 주간 -> 월간 합산에 공통으로 사용하는 count 병합 함수다.
    merged = Counter(empty_emotion_counts())
    for counts in count_sources:
        for emotion, count in counts.items():
            _validate_emotion_label(emotion)
            merged[emotion] += count
    return {label: int(merged[label]) for label in EMOTION_LABELS}

# 집계 결과에서 공동 1등과 공동 2등 규칙을 반영해 상위 감정을 추출한다.
def extract_top_emotions(counts: EmotionCounts, top_k: int = 2) -> List[Dict[str, int | str]]:
    if top_k < 1:
        raise ValueError("top_k는 1 이상이어야 함.")

    for emotion in counts:
        _validate_emotion_label(emotion)

    # count 내림차순을 기본으로 하고, 동률이면 감정 라벨 고정 순서를 따른다.
    sorted_items = sorted(
        counts.items(),
        key=lambda item: (-item[1], EMOTION_LABELS.index(item[0])),
    )
    positive_items = [item for item in sorted_items if item[1] > 0]
    if not positive_items:
        return []

    # top_k번째 감정의 count를 컷오프로 삼아 공동 1등/2등을 모두 포함한다.
    cutoff_index = min(top_k, len(positive_items)) - 1
    cutoff_count = positive_items[cutoff_index][1]
    top_items = [item for item in positive_items if item[1] >= cutoff_count]
    return [{"label": label, "count": count} for label, count in top_items]


# 상위 감정 후보가 4개 이상이면 감정이 한쪽으로 모이지 않은 혼합 상태로 본다.
def is_mixed_emotion_state(top_emotions: Sequence[Dict[str, int | str]]) -> bool:
    return len(top_emotions) >= 4

# 문장별 감정 예측 결과를 저장용 레코드 형태로 변환한다.
def build_sentence_emotion_records(
    texts: Sequence[str],
    emotions: Sequence[str],
    record_date: str | date,
) -> List[SentenceEmotionRecord]:
    # 모델 추론 결과를 문장 단위 저장 포맷으로 맞춘다.
    if len(texts) != len(emotions):
        raise ValueError("texts와 emotions의 길이는 같아야 함.")

    normalized_date = _normalize_date(record_date)
    records: List[SentenceEmotionRecord] = []
    for text, emotion in zip(texts, emotions):
        _validate_emotion_label(emotion)
        records.append(
            {
                "date": normalized_date,
                "text": text,
                "emotion": emotion,
            }
        )
    return records

# 문장별 감정 결과를 날짜 기준으로 합쳐 일간 집계를 만든다.
def aggregate_daily_emotions(
    sentence_records: Sequence[SentenceEmotionRecord],
    target_date: str | date | None = None,
) -> EmotionAggregate:
    # 일간 집계는 같은 날짜의 문장별 감정 결과만 모아서 count 한다.
    if not sentence_records and target_date is None:
        raise ValueError("sentence_records가 비어 있으면 target_date가 필요함.")

    normalized_date = _normalize_date(target_date) if target_date is not None else str(sentence_records[0]["date"])
    filtered_records = [record for record in sentence_records if record["date"] == normalized_date]

    counts = empty_emotion_counts()
    for record in filtered_records:
        emotion = str(record["emotion"])
        _validate_emotion_label(emotion)
        counts[emotion] += 1

    top_emotions = extract_top_emotions(counts)

    return {
        "date": normalized_date,
        "counts": counts,
        "top_emotions": top_emotions,
        "is_mixed": is_mixed_emotion_state(top_emotions),
        "total_entries": len(filtered_records),
    }

# 일간 집계 결과 7일치를 합쳐 주간 집계를 만든다.
def aggregate_weekly_emotions(
    daily_aggregates: Sequence[EmotionAggregate],
    week_start: str | date,
    week_end: str | date,
) -> EmotionAggregate:
    # 주간 집계는 원문이 아니라 일간 집계 결과를 다시 합산한다.
    merged_counts = merge_emotion_counts(
        aggregate["counts"] for aggregate in daily_aggregates if isinstance(aggregate.get("counts"), dict)
    )
    top_emotions = extract_top_emotions(merged_counts)
    return {
        "week_start": _normalize_date(week_start),
        "week_end": _normalize_date(week_end),
        "counts": merged_counts,
        "top_emotions": top_emotions,
        "is_mixed": is_mixed_emotion_state(top_emotions),
        "total_entries": sum(int(aggregate.get("total_entries", 0)) for aggregate in daily_aggregates),
        "source_days": len(daily_aggregates),
    }

# 주간 집계 결과 4주치를 합쳐 월간 집계를 만든다.
def aggregate_monthly_emotions(
    weekly_aggregates: Sequence[EmotionAggregate],
    month: str,
) -> EmotionAggregate:
    if not month:
        raise ValueError("month 값이 필요함.")

    # 월간 집계는 최근 4주의 주간 집계 결과를 입력으로 받는다.
    merged_counts = merge_emotion_counts(
        aggregate["counts"] for aggregate in weekly_aggregates if isinstance(aggregate.get("counts"), dict)
    )
    top_emotions = extract_top_emotions(merged_counts)
    return {
        "month": month,
        "counts": merged_counts,
        "top_emotions": top_emotions,
        "is_mixed": is_mixed_emotion_state(top_emotions),
        "total_entries": sum(int(aggregate.get("total_entries", 0)) for aggregate in weekly_aggregates),
        "source_weeks": len(weekly_aggregates),
    }
