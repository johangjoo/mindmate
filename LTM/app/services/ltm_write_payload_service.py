from __future__ import annotations

from typing import Any

from LTM.app.models.ltm import DedupDecision, LTMDocument, LTMWrite, MemoryCandidate


class LTMWritePayloadError(ValueError):
    """후보 결과와 중복 판단 결과를 안전하게 합칠 수 없을 때 발생한다."""


def _build_document(
    *,
    user_id: str,
    source_interaction_id: str,
    candidate: MemoryCandidate,
    supersedes_memory_id: str | None = None,
) -> dict[str, Any]:
    # 하나의 후보 결과를 저장소에 넣을 장기기억 문서 형태로 바꾼다.
    # 후보 판정 결과를 장기기억 문서의 본문으로 사용한다.
    return LTMDocument(
        user_id=user_id,
        source_interaction_id=source_interaction_id,
        category=candidate.category,
        normalized_fact=candidate.normalized_fact,
        keywords=candidate.keywords,
        confidence=candidate.confidence,
        supersedes_memory_id=supersedes_memory_id,
    ).to_dict()


def build_ltm_write_payload(
    *,
    user_id: str,
    source_interaction_id: str,
    memory_candidates: list[dict[str, Any]],
    dedup_results: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """
    후보 판정 결과와 중복 판단 결과를 저장소 반영용 payload로 합친다.

    memory_candidates는 복수 후보 판정 프롬프트 결과이고,
    dedup_results는 복수 중복/갱신 판단 프롬프트 결과다.
    """
    candidates = [MemoryCandidate.from_dict(item) for item in memory_candidates]
    decisions = [DedupDecision.from_dict(item) for item in dedup_results]
    # candidate_index가 중복되면 뒤의 값이 앞의 값을 덮어쓰므로 미리 차단한다.
    decisions_by_index: dict[int, DedupDecision] = {}
    for decision in decisions:
        if decision.candidate_index in decisions_by_index:
            raise LTMWritePayloadError(
                f"중복된 dedup decision candidate_index가 있습니다: "
                f"{decision.candidate_index}"
            )
        decisions_by_index[decision.candidate_index] = decision

    for decision in decisions:
        if decision.candidate_index < 0 or decision.candidate_index >= len(candidates):
            raise LTMWritePayloadError(
                f"candidate_index {decision.candidate_index}는 memory_candidates "
                "범위를 벗어났습니다."
            )

    writes: list[LTMWrite] = []

    for index, candidate in enumerate(candidates):
        if index not in decisions_by_index:
            raise LTMWritePayloadError(
                f"Missing dedup decision for memory candidate index {index}."
            )

        decision = decisions_by_index[index]

        if decision.decision == "insert":
            # 완전히 새로운 기억은 새 문서를 만들어 저장소가 insert 하도록 넘긴다.
            writes.append(
                LTMWrite(
                    action="insert",
                    target_memory_id=None,
                    document=_build_document(
                        user_id=user_id,
                        source_interaction_id=source_interaction_id,
                        candidate=candidate,
                    ),
                    reason=decision.reason,
                )
            )
            continue

        if decision.decision == "update":
            if not decision.matched_memory_id:
                raise LTMWritePayloadError(
                    f"Update decision for candidate index {index} is missing "
                    "matched_memory_id."
                )

            # 의미가 바뀌는 갱신은 새 기억이 어떤 기억을 대체하는지 연결한다.
            writes.append(
                LTMWrite(
                    action="update",
                    target_memory_id=decision.matched_memory_id,
                    document=_build_document(
                        user_id=user_id,
                        source_interaction_id=source_interaction_id,
                        candidate=candidate,
                        supersedes_memory_id=decision.supersedes_memory_id
                        or decision.matched_memory_id,
                    ),
                    reason=decision.reason,
                )
            )
            continue

        if decision.decision == "duplicate":
            if not decision.matched_memory_id:
                raise LTMWritePayloadError(
                    f"Duplicate decision for candidate index {index} is missing "
                    "matched_memory_id."
                )

            # 중복 기억은 새 문서를 만들지 않고 저장을 생략한다.
            writes.append(
                LTMWrite(
                    action="skip",
                    target_memory_id=decision.matched_memory_id,
                    document=None,
                    reason=decision.reason,
                )
            )
            continue

        raise LTMWritePayloadError(
            f"Unsupported dedup decision '{decision.decision}' for "
            f"candidate index {index}."
        )

    return {"writes": [item.to_dict() for item in writes]}
