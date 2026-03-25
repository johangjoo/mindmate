from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol


def utc_now_iso() -> str:
    """저장소 계층에서 공통으로 사용할 UTC 시각 문자열을 만든다."""
    return datetime.now(timezone.utc).isoformat()


class AsyncCursor(Protocol):
    def limit(self, value: int) -> "AsyncCursor": ...

    async def to_list(self, length: int) -> list[dict[str, Any]]: ...


class AsyncMongoCollection(Protocol):
    def find(self, query: dict[str, Any]) -> AsyncCursor: ...

    async def insert_one(self, document: dict[str, Any]) -> Any: ...

    async def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
    ) -> Any: ...


@dataclass(frozen=True)
class LTMRepositoryResult:
    """저장소 반영 결과를 카운트 형태로 요약한다."""

    inserted_count: int
    updated_count: int
    skipped_count: int

    def to_dict(self) -> dict[str, int]:
        return {
            "inserted_count": self.inserted_count,
            "updated_count": self.updated_count,
            "skipped_count": self.skipped_count,
        }


class MongoLTMRepository:
    """장기기억 조회와 저장을 담당하는 MongoDB 저장소 구현."""

    def __init__(self, collection: AsyncMongoCollection) -> None:
        self.collection = collection

    async def find_existing_memories(
        self,
        *,
        user_id: str,
        memory_candidates: list[dict[str, Any]],
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        # 현재 후보와 겹칠 가능성이 있는 활성 장기기억만 미리 조회한다.
        if limit <= 0 or not memory_candidates:
            return []

        categories = sorted(
            {
                candidate["category"]
                for candidate in memory_candidates
                if candidate.get("category")
            }
        )
        normalized_facts = sorted(
            {
                candidate["normalized_fact"]
                for candidate in memory_candidates
                if candidate.get("normalized_fact")
            }
        )
        keywords = sorted(
            {
                keyword
                for candidate in memory_candidates
                for keyword in candidate.get("keywords", [])
                if keyword
            }
        )

        query: dict[str, Any] = {
            "user_id": user_id,
            "status": "active",
        }

        if categories or normalized_facts or keywords:
            or_clauses: list[dict[str, Any]] = []
            if categories:
                or_clauses.append({"category": {"$in": categories}})
            if normalized_facts:
                or_clauses.append({"normalized_fact": {"$in": normalized_facts}})
            if keywords:
                or_clauses.append({"keywords": {"$in": keywords}})
            query["$or"] = or_clauses

        cursor = self.collection.find(query).limit(limit)
        return await cursor.to_list(length=limit)

    async def apply_writes(
        self,
        *,
        writes: list[dict[str, Any]],
    ) -> dict[str, int]:
        # 오케스트레이터가 만든 write 액션 목록을 실제 저장소 작업으로 반영한다.
        inserted_count = 0
        updated_count = 0
        skipped_count = 0

        for write in writes:
            action = write["action"]
            target_memory_id = write.get("target_memory_id")
            document = write.get("document")

            if action == "insert":
                if document is None:
                    raise ValueError("insert action requires a document.")
                await self.collection.insert_one(self._prepare_document(document))
                inserted_count += 1
                continue

            if action == "update":
                if document is None:
                    raise ValueError("update action requires a document.")
                if not target_memory_id:
                    raise ValueError("update action requires target_memory_id.")

                # 이전 기억은 비활성화하고, 새 기억 문서를 추가한다.
                await self.collection.update_one(
                    {
                        "memory_id": target_memory_id,
                        "user_id": document["user_id"],
                        "status": "active",
                    },
                    {
                        "$set": {
                            "status": "updated",
                            "updated_at": utc_now_iso(),
                        }
                    },
                )
                await self.collection.insert_one(self._prepare_document(document))
                inserted_count += 1
                updated_count += 1
                continue

            if action == "skip":
                skipped_count += 1
                continue

            raise ValueError(f"Unsupported write action: {action}")

        return LTMRepositoryResult(
            inserted_count=inserted_count,
            updated_count=updated_count,
            skipped_count=skipped_count,
        ).to_dict()

    def _prepare_document(self, document: dict[str, Any]) -> dict[str, Any]:
        # 저장 직전 공통 메타데이터를 채워 MongoDB 문서 형태를 완성한다.
        prepared_document = dict(document)
        now = utc_now_iso()

        # DB 계층에서 공통 메타데이터를 보정해 문서 모양을 안정화한다.
        prepared_document.setdefault("memory_id", str(uuid.uuid4()))
        prepared_document.setdefault("status", "active")
        prepared_document.setdefault("created_at", now)
        prepared_document["updated_at"] = now

        return prepared_document
