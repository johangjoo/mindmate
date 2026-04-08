from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Dict, Iterable, List, Sequence

from emotion_anal.model.architectures.emotion_labels import EMOTION_LABELS


EmotionCounts = Dict[str, int]
SentenceEmotionRecord = Dict[str, str]
EmotionAggregate = Dict[str, object]


def empty_emotion_counts() -> EmotionCounts:
    return {label: 0 for label in EMOTION_LABELS}


def _normalize_date(value: str | date) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return value


def _validate_emotion_label(emotion: str) -> None:
    if emotion not in EMOTION_LABELS:
        raise ValueError(f"정의되지 않은 감정 라벨임: {emotion}")


def merge_emotion_counts(count_sources: Iterable[EmotionCounts]) -> EmotionCounts:
    merged = Counter(empty_emotion_counts())
    for counts in count_sources:
        for emotion, count in counts.items():
            _validate_emotion_label(emotion)
            merged[emotion] += count
    return {label: int(merged[label]) for label in EMOTION_LABELS}


def extract_top_emotions(counts: EmotionCounts, top_k: int = 2) -> List[Dict[str, int | str]]:
    if top_k < 1:
        raise ValueError("top_k는 1 이상이어야 함.")

    for emotion in counts:
        _validate_emotion_label(emotion)

    sorted_items = sorted(
        counts.items(),
        key=lambda item: (-item[1], EMOTION_LABELS.index(item[0])),
    )
    top_items = [item for item in sorted_items if item[1] > 0][:top_k]
    return [{"label": label, "count": count} for label, count in top_items]


def build_sentence_emotion_records(
    texts: Sequence[str],
    emotions: Sequence[str],
    record_date: str | date,
) -> List[SentenceEmotionRecord]:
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


def aggregate_daily_emotions(
    sentence_records: Sequence[SentenceEmotionRecord],
    target_date: str | date | None = None,
) -> EmotionAggregate:
    if not sentence_records and target_date is None:
        raise ValueError("sentence_records가 비어 있으면 target_date가 필요함.")

    normalized_date = _normalize_date(target_date) if target_date is not None else str(sentence_records[0]["date"])
    filtered_records = [record for record in sentence_records if record["date"] == normalized_date]

    counts = empty_emotion_counts()
    for record in filtered_records:
        emotion = str(record["emotion"])
        _validate_emotion_label(emotion)
        counts[emotion] += 1

    return {
        "date": normalized_date,
        "counts": counts,
        "top_emotions": extract_top_emotions(counts),
        "total_entries": len(filtered_records),
    }


def aggregate_weekly_emotions(
    daily_aggregates: Sequence[EmotionAggregate],
    week_start: str | date,
    week_end: str | date,
) -> EmotionAggregate:
    merged_counts = merge_emotion_counts(
        aggregate["counts"] for aggregate in daily_aggregates if isinstance(aggregate.get("counts"), dict)
    )
    return {
        "week_start": _normalize_date(week_start),
        "week_end": _normalize_date(week_end),
        "counts": merged_counts,
        "top_emotions": extract_top_emotions(merged_counts),
        "total_entries": sum(int(aggregate.get("total_entries", 0)) for aggregate in daily_aggregates),
        "source_days": len(daily_aggregates),
    }


def aggregate_monthly_emotions(
    weekly_aggregates: Sequence[EmotionAggregate],
    month: str,
) -> EmotionAggregate:
    if not month:
        raise ValueError("month 값이 필요함.")

    merged_counts = merge_emotion_counts(
        aggregate["counts"] for aggregate in weekly_aggregates if isinstance(aggregate.get("counts"), dict)
    )
    return {
        "month": month,
        "counts": merged_counts,
        "top_emotions": extract_top_emotions(merged_counts),
        "total_entries": sum(int(aggregate.get("total_entries", 0)) for aggregate in weekly_aggregates),
        "source_weeks": len(weekly_aggregates),
    }
