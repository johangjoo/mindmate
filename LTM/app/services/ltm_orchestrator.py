from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from LTM.app.services.ltm_write_payload_service import build_ltm_write_payload


def _strip_speaker_prefix(message: str) -> str:
    # 대화 로그 문자열에서 화자 표기를 제거해 실제 발화 내용만 남긴다.
    # 발화 앞에 붙은 화자 접두사를 제거해 순수 텍스트만 남긴다.
    prefixes = ("User:", "AI:")
    for prefix in prefixes:
        if message.startswith(prefix):
            return message[len(prefix) :].strip()
    return message.strip()


def _extract_latest_user_utterance(chat_history: list[str]) -> str | None:
    # 최근 대화 로그 중 장기기억 후보 판정에 사용할 마지막 사용자 발화를 찾는다.
    # 장기기억 추출 대상은 가장 최근 사용자 발화로 제한한다.
    for entry in reversed(chat_history):
        if entry.startswith("User:"):
            utterance = _strip_speaker_prefix(entry)
            if utterance:
                return utterance
    return None


def _build_recent_context(chat_history: list[str], *, max_items: int) -> list[str]:
    # 후보 판정 프롬프트에 함께 넘길 직전 대화 문맥을 경량 리스트로 만든다.
    if max_items <= 0:
        return []
    # 현재 발화는 별도 인자로 전달하므로, 최근 문맥에는 직전 대화만 남긴다.
    context_items = chat_history[:-1][-max_items:]
    return [
        stripped
        for item in context_items
        if (stripped := _strip_speaker_prefix(item))
    ]


class MemoryCandidateExtractor(Protocol):
    async def __call__(
        self,
        *,
        user_id: str,
        user_utterance: str,
        recent_context: list[str],
    ) -> dict[str, Any]: ...


class MemoryDedupEvaluator(Protocol):
    async def __call__(
        self,
        *,
        user_id: str,
        memory_candidates: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> dict[str, Any]: ...


class LTMRepository(Protocol):
    async def find_existing_memories(
        self,
        *,
        user_id: str,
        memory_candidates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]: ...

    async def apply_writes(
        self,
        *,
        writes: list[dict[str, Any]],
    ) -> None: ...


@dataclass(frozen=True)
class LTMOrchestrationResult:
    """오케스트레이터 1회 실행 결과를 요약한 구조."""

    user_id: str
    source_interaction_id: str
    latest_user_utterance: str | None
    memory_candidates: list[dict[str, Any]]
    existing_memories: list[dict[str, Any]]
    dedup_results: list[dict[str, Any]]
    writes: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        # 상위 계층에서 바로 직렬화해 사용할 수 있도록 실행 결과를 dict로 변환한다.
        return {
            "user_id": self.user_id,
            "source_interaction_id": self.source_interaction_id,
            "latest_user_utterance": self.latest_user_utterance,
            "memory_candidates": self.memory_candidates,
            "existing_memories": self.existing_memories,
            "dedup_results": self.dedup_results,
            "writes": self.writes,
        }


async def extract_and_store_ltm(
    *,
    user_id: str,
    source_interaction_id: str,
    chat_history: list[str],
    memory_candidate_extractor: MemoryCandidateExtractor,
    memory_dedup_evaluator: MemoryDedupEvaluator,
    ltm_repository: LTMRepository,
    recent_context_items: int = 6,
) -> dict[str, Any]:
    """완료된 대화 턴 하나를 기준으로 LTM 저장 파이프라인을 수행한다."""
    # 현재 턴에서 저장 후보가 될 최신 사용자 발화를 먼저 찾는다.
    latest_user_utterance = _extract_latest_user_utterance(chat_history)
    if not latest_user_utterance:
        # 사용자 발화가 없으면 장기기억으로 저장할 내용도 없다.
        return LTMOrchestrationResult(
            user_id=user_id,
            source_interaction_id=source_interaction_id,
            latest_user_utterance=None,
            memory_candidates=[],
            existing_memories=[],
            dedup_results=[],
            writes=[],
        ).to_dict()

    # 최신 발화와 함께 전달할 최근 대화 문맥을 정리한다.
    recent_context = _build_recent_context(
        chat_history,
        max_items=recent_context_items,
    )

    # LLM 후보 판정기를 호출해 저장 가능한 장기기억 후보를 추출한다.
    candidate_payload = await memory_candidate_extractor(
        user_id=user_id,
        user_utterance=latest_user_utterance,
        recent_context=recent_context,
    )
    memory_candidates = list(candidate_payload.get("memory_candidates", []))

    if not memory_candidates:
        # 후보 판정 결과가 비어 있으면 저장 단계로 넘어가지 않는다.
        return LTMOrchestrationResult(
            user_id=user_id,
            source_interaction_id=source_interaction_id,
            latest_user_utterance=latest_user_utterance,
            memory_candidates=[],
            existing_memories=[],
            dedup_results=[],
            writes=[],
        ).to_dict()

    # 기존 장기기억과 비교할 후보군을 저장소에서 미리 조회한다.
    existing_memories = await ltm_repository.find_existing_memories(
        user_id=user_id,
        memory_candidates=memory_candidates,
    )

    # 중복/갱신 판단 결과로 각 후보의 최종 DB 액션을 결정한다.
    dedup_payload = await memory_dedup_evaluator(
        user_id=user_id,
        memory_candidates=memory_candidates,
        existing_memories=existing_memories,
    )
    dedup_results = list(dedup_payload.get("results", []))

    write_payload = build_ltm_write_payload(
        user_id=user_id,
        source_interaction_id=source_interaction_id,
        memory_candidates=memory_candidates,
        dedup_results=dedup_results,
    )
    writes = write_payload["writes"]

    if writes:
        # 실제 MongoDB 반영 방식은 저장소 계층이 책임진다.
        await ltm_repository.apply_writes(writes=writes)

    return LTMOrchestrationResult(
        user_id=user_id,
        source_interaction_id=source_interaction_id,
        latest_user_utterance=latest_user_utterance,
        memory_candidates=memory_candidates,
        existing_memories=existing_memories,
        dedup_results=dedup_results,
        writes=writes,
    ).to_dict()
