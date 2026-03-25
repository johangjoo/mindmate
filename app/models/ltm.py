from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    """저장용 문서에 넣을 UTC 기준 ISO-8601 시각을 반환한다."""
    return datetime.now(timezone.utc).isoformat()


def _normalize_keywords(keywords: list[Any]) -> list[str]:
    """키워드 배열에서 공백과 중복을 제거해 저장 형태를 안정화한다."""
    normalized: list[str] = []
    seen: set[str] = set()

    for keyword in keywords:
        value = str(keyword).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)

    return normalized


@dataclass(frozen=True)
class MemoryCandidate:
    """장기기억 후보 판정 프롬프트가 반환한 정규화 후보."""

    category: str
    normalized_fact: str
    keywords: list[str]
    confidence: float
    reason: str

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "MemoryCandidate":
        # LLM 후보 판정 결과를 검증 가능한 내부 모델로 변환한다.
        normalized_fact = str(payload["normalized_fact"]).strip()
        if not normalized_fact:
            raise ValueError("normalized_fact는 비어 있을 수 없습니다.")

        category = str(payload["category"]).strip()
        if not category:
            raise ValueError("category는 비어 있을 수 없습니다.")

        confidence = float(payload["confidence"])
        if not 0 <= confidence <= 1:
            raise ValueError("confidence는 0과 1 사이여야 합니다.")

        return cls(
            category=category,
            normalized_fact=normalized_fact,
            keywords=_normalize_keywords(list(payload.get("keywords", []))),
            confidence=confidence,
            reason=str(payload["reason"]).strip(),
        )


@dataclass(frozen=True)
class DedupDecision:
    """중복/갱신 판단 프롬프트가 반환한 판단 결과."""

    candidate_index: int
    decision: str
    matched_memory_id: str | None
    supersedes_memory_id: str | None
    reason: str

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DedupDecision":
        # 중복/갱신 판단 결과를 내부 판단 모델로 변환한다.
        decision = str(payload["decision"]).strip()
        if decision not in {"insert", "update", "duplicate"}:
            raise ValueError(f"지원하지 않는 decision 값입니다: {decision}")

        return cls(
            candidate_index=int(payload["candidate_index"]),
            decision=decision,
            matched_memory_id=payload.get("matched_memory_id"),
            supersedes_memory_id=payload.get("supersedes_memory_id"),
            reason=str(payload["reason"]).strip(),
        )


@dataclass(frozen=True)
class LTMDocument:
    """MongoDB에 저장할 장기기억 문서."""

    user_id: str
    source_interaction_id: str
    category: str
    normalized_fact: str
    keywords: list[str]
    confidence: float
    status: str = "active"
    supersedes_memory_id: str | None = None
    embedding: list[float] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        # DB 필드명이 흔들리지 않도록 직렬화 결과를 명시적으로 고정한다.
        return {
            "user_id": self.user_id,
            "source_interaction_id": self.source_interaction_id,
            "category": self.category,
            "normalized_fact": self.normalized_fact,
            "keywords": _normalize_keywords(self.keywords),
            "confidence": self.confidence,
            "status": self.status,
            "supersedes_memory_id": self.supersedes_memory_id,
            "embedding": self.embedding,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class LTMWrite:
    """저장소 계층이 그대로 반영할 수 있는 최종 쓰기 액션."""

    action: str
    target_memory_id: str | None
    document: dict[str, Any] | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        # 저장소 계층에서는 단순 dict 형태만 다루도록 맞춘다.
        return {
            "action": self.action,
            "target_memory_id": self.target_memory_id,
            "document": self.document,
            "reason": self.reason,
        }
