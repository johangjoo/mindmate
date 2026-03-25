"""Redis와 MongoDB를 다루는 간단한 저장/검색 헬퍼 모음."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import redis
import pymongo

if __package__ and "." in __package__:
    from ..config import (
        MONGO_DB_NAME,
        MONGO_URI,
        REDIS_HOST,
        REDIS_PORT,
        STM_MAX_PAIRS,
        STM_TTL,
    )
else:
    from config import (
        MONGO_DB_NAME,
        MONGO_URI,
        REDIS_HOST,
        REDIS_PORT,
        STM_MAX_PAIRS,
        STM_TTL,
    )


def _utc_now_iso() -> str:
    """현재 UTC 시각을 ISO-8601 문자열로 만든다."""
    return datetime.now(timezone.utc).isoformat()


def _make_redis() -> redis.Redis:
    """Redis 연결 객체를 만든다."""
    return redis.Redis(
        host=REDIS_HOST,
        port=REDIS_PORT,
        db=0,
        decode_responses=True,
        socket_connect_timeout=3,
    )


def _make_mongo_collection() -> pymongo.collection.Collection:
    """MongoDB의 memories 컬렉션 객체를 만든다."""
    client = pymongo.MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
    return client[MONGO_DB_NAME]["memories"]


def save_short_term_memory(user_id: str, user_msg: str, ai_response: str) -> None:
    """사용자 발화와 AI 응답을 짧은 기억(STM)으로 저장한다."""
    try:
        r = _make_redis()
        stm_key = f"stm:{user_id}"
        r.rpush(stm_key, f"User: {user_msg}", f"AI: {ai_response}")
        # 최근 대화 몇 쌍만 남겨 두고 오래된 내용은 잘라낸다.
        r.ltrim(stm_key, -(STM_MAX_PAIRS * 2), -1)
        r.expire(stm_key, STM_TTL)
    except redis.RedisError as exc:
        print(f"[DB] STM save failed: {exc}")


def get_short_term_memory(user_id: str) -> list[str]:
    """저장된 짧은 기억(STM) 목록을 읽어 온다."""
    try:
        r = _make_redis()
        return r.lrange(f"stm:{user_id}", 0, -1)
    except redis.RedisError as exc:
        print(f"[DB] STM read failed: {exc}")
        return []


def clear_short_term_memory(user_id: str) -> None:
    """짧은 기억(STM)을 전부 비운다."""
    try:
        r = _make_redis()
        r.delete(f"stm:{user_id}")
    except redis.RedisError as exc:
        print(f"[DB] STM clear failed: {exc}")


def save_long_term_memory(
    user_id: str,
    category: str,
    normalized_fact: str,
    keywords: list[str] | None = None,
    confidence: float = 1.0,
    source_interaction_id: str | None = None,
    embedding: list[float] | None = None,
) -> str:
    """장기기억(LTM) 문서를 MongoDB에 저장한다."""
    try:
        col = _make_mongo_collection()
        memory_id = str(uuid.uuid4())
        now = _utc_now_iso()
        doc = {
            "memory_id": memory_id,
            "user_id": user_id,
            "source_interaction_id": source_interaction_id or str(uuid.uuid4()),
            "category": category,
            "normalized_fact": normalized_fact,
            "keywords": _normalize_keywords(keywords or []),
            "confidence": confidence,
            "status": "active",
            "supersedes_memory_id": None,
            "embedding": embedding or [],
            "created_at": now,
            "updated_at": now,
        }
        col.insert_one(doc)
        print(f"[DB] LTM saved: {memory_id} (category={category})")
        return memory_id
    except pymongo.errors.PyMongoError as exc:
        print(f"[DB] LTM save failed: {exc}")
        return ""


def search_long_term_memory(
    user_id: str,
    keyword: str,
    category: Optional[str] = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """키워드로 장기기억을 검색한다."""
    try:
        col = _make_mongo_collection()
        query: dict[str, Any] = {
            "user_id": user_id,
            "status": "active",
            "$or": [
                {"normalized_fact": {"$regex": keyword, "$options": "i"}},
                {"keywords": {"$in": [keyword]}},
                {"category": {"$regex": keyword, "$options": "i"}},
            ],
        }
        if category:
            query["category"] = category

        cursor = col.find(query, {"_id": 0, "embedding": 0}).limit(limit)
        results = list(cursor)
        print(f"[DB] LTM search done: '{keyword}' -> {len(results)} result(s)")
        return results
    except pymongo.errors.PyMongoError as exc:
        print(f"[DB] LTM search failed: {exc}")
        return []


def update_long_term_memory(
    user_id: str,
    target_memory_id: str,
    new_normalized_fact: str,
    category: str,
    keywords: list[str] | None = None,
    confidence: float = 1.0,
    source_interaction_id: str | None = None,
) -> str:
    """기존 기억을 비활성화하고 새 기억을 추가하는 방식으로 갱신한다."""
    try:
        col = _make_mongo_collection()
        now = _utc_now_iso()

        # 이전 기억은 active 상태에서 updated 상태로 바꾼다.
        col.update_one(
            {"memory_id": target_memory_id, "user_id": user_id, "status": "active"},
            {"$set": {"status": "updated", "updated_at": now}},
        )

        # 새 문서는 이전 기억 ID를 가리키도록 연결해서 저장한다.
        new_memory_id = str(uuid.uuid4())
        doc = {
            "memory_id": new_memory_id,
            "user_id": user_id,
            "source_interaction_id": source_interaction_id or str(uuid.uuid4()),
            "category": category,
            "normalized_fact": new_normalized_fact,
            "keywords": _normalize_keywords(keywords or []),
            "confidence": confidence,
            "status": "active",
            "supersedes_memory_id": target_memory_id,
            "embedding": [],
            "created_at": now,
            "updated_at": now,
        }
        col.insert_one(doc)
        print(f"[DB] LTM updated: {target_memory_id} -> {new_memory_id}")
        return new_memory_id
    except pymongo.errors.PyMongoError as exc:
        print(f"[DB] LTM update failed: {exc}")
        return ""


def get_recent_long_term_memories(user_id: str, limit: int = 10) -> list[dict[str, Any]]:
    """최근에 저장된 장기기억을 최신순으로 가져온다."""
    try:
        col = _make_mongo_collection()
        cursor = (
            col.find({"user_id": user_id, "status": "active"}, {"_id": 0, "embedding": 0})
            .sort("created_at", pymongo.DESCENDING)
            .limit(limit)
        )
        return list(cursor)
    except pymongo.errors.PyMongoError as exc:
        print(f"[DB] LTM recent read failed: {exc}")
        return []


def _normalize_keywords(keywords: list[Any]) -> list[str]:
    """공백과 중복을 제거해 검색용 키워드 목록을 정리한다."""
    normalized: list[str] = []
    seen: set[str] = set()
    for kw in keywords:
        value = str(kw).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized
