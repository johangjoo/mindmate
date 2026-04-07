from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bson import ObjectId
from fastapi import FastAPI, HTTPException, Query
from pydantic import ValidationError

from server.database import (
    ensure_indexes,
    get_interactions_collection,
    get_memory_summaries_collection,
    get_tasks_collection,
    get_user_profiles_collection,
    ping_database,
)
from server.schemas import (
    InteractionCreate,
    MemorySummaryCreate,
    TaskCreate,
    TextIngestCreate,
    UserProfileCreate,
)


app = FastAPI(title="Mindmate Server")
BASE_DIR = Path(__file__).resolve().parent
TEST_USER_FILE = BASE_DIR / "fixtures" / "test_user.json"


@app.on_event("startup")
def startup() -> None:
    ensure_indexes()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db")
def health_db() -> dict[str, str]:
    try:
        ping_database()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"MongoDB connection failed: {exc}") from exc

    return {"status": "ok", "db": "ok"}


@app.post("/users")
def create_user_profile(profile: UserProfileCreate) -> dict[str, Any]:
    users = get_user_profiles_collection()
    document = profile.model_dump(mode="json")
    document["created_at"] = now_iso()

    inserted = users.insert_one(document)
    created = users.find_one({"_id": inserted.inserted_id})
    if created is None:
        raise HTTPException(status_code=500, detail="User was inserted but could not be read back.")

    return serialize_user(created)


@app.post("/users/import-test-file")
def import_test_user_file() -> dict[str, Any]:
    if not TEST_USER_FILE.exists():
        raise HTTPException(status_code=404, detail=f"Test user file not found: {TEST_USER_FILE}")

    try:
        raw = json.loads(TEST_USER_FILE.read_text(encoding="utf-8"))
        profile = UserProfileCreate.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.errors()) from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in test user file: {exc}") from exc

    return create_user_profile(profile)


@app.get("/users")
def list_user_profiles() -> list[dict[str, Any]]:
    users = get_user_profiles_collection().find().sort("created_at", -1)
    return [serialize_user(user) for user in users]


@app.get("/users/{user_id}")
def get_user_profile(user_id: str) -> dict[str, Any]:
    return serialize_user(require_user_profile(user_id))


@app.post("/users/{user_id}/interactions")
def create_interaction(user_id: str, payload: InteractionCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    document = payload.model_dump(mode="json")
    document["user_id"] = user_id
    document["created_at"] = payload.created_at.isoformat() if payload.created_at else now_iso()
    return insert_interaction_document(document)


@app.post("/users/{user_id}/ingest-text")
def ingest_text(user_id: str, payload: TextIngestCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    document = {
        "user_id": user_id,
        "session_id": payload.session_id,
        "user_message": payload.raw_text,
        "assistant_message": "",
        "source": payload.source,
        "tags": payload.tags,
        "created_at": payload.created_at.isoformat() if payload.created_at else now_iso(),
        "ingest_type": "raw_text",
    }
    return insert_interaction_document(document)


@app.get("/users/{user_id}/interactions")
def list_interactions(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    session_id: str | None = None,
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if session_id:
        query["session_id"] = session_id

    interactions = get_interactions_collection().find(query).sort("created_at", -1).limit(limit)
    return [serialize_document(item) for item in interactions]


@app.post("/users/{user_id}/summaries")
def create_memory_summary(user_id: str, payload: MemorySummaryCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    summaries = get_memory_summaries_collection()
    document = payload.model_dump(mode="json")
    document["user_id"] = user_id
    document["created_at"] = (
        payload.created_at.isoformat() if payload.created_at else now_iso()
    )

    inserted = summaries.insert_one(document)
    created = summaries.find_one({"_id": inserted.inserted_id})
    if created is None:
        raise HTTPException(status_code=500, detail="Summary was inserted but could not be read back.")

    return serialize_document(created)


@app.get("/users/{user_id}/summaries")
def list_memory_summaries(
    user_id: str,
    limit: int = Query(default=10, ge=1, le=100),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    summaries = get_memory_summaries_collection().find({"user_id": user_id}).sort("created_at", -1).limit(limit)
    return [serialize_document(item) for item in summaries]


@app.post("/users/{user_id}/tasks")
def create_task(user_id: str, payload: TaskCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    tasks = get_tasks_collection()
    document = payload.model_dump(mode="json")
    document["user_id"] = user_id
    document["created_at"] = (
        payload.created_at.isoformat() if payload.created_at else now_iso()
    )

    inserted = tasks.insert_one(document)
    created = tasks.find_one({"_id": inserted.inserted_id})
    if created is None:
        raise HTTPException(status_code=500, detail="Task was inserted but could not be read back.")

    return serialize_document(created)


@app.get("/users/{user_id}/tasks")
def list_tasks(
    user_id: str,
    status: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if status:
        query["status"] = status

    tasks = get_tasks_collection().find(query).sort("created_at", -1).limit(limit)
    return [serialize_document(item) for item in tasks]


@app.get("/users/{user_id}/context")
def get_user_context(
    user_id: str,
    interaction_limit: int = Query(default=10, ge=1, le=50),
    summary_limit: int = Query(default=5, ge=1, le=20),
    task_limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    profile = serialize_user(require_user_profile(user_id))
    interactions = list_interactions(user_id=user_id, limit=interaction_limit, session_id=None)
    summaries = list_memory_summaries(user_id=user_id, limit=summary_limit)
    tasks = list_tasks(user_id=user_id, status="pending", limit=task_limit)

    return {
        "user": profile,
        "recent_interactions": interactions,
        "recent_summaries": summaries,
        "pending_tasks": tasks,
    }


def insert_interaction_document(document: dict[str, Any]) -> dict[str, Any]:
    interactions = get_interactions_collection()
    inserted = interactions.insert_one(document)
    created = interactions.find_one({"_id": inserted.inserted_id})
    if created is None:
        raise HTTPException(status_code=500, detail="Interaction was inserted but could not be read back.")
    return serialize_document(created)


def serialize_user(document: dict[str, Any]) -> dict[str, Any]:
    return serialize_document(document)


def serialize_document(document: dict[str, Any]) -> dict[str, Any]:
    serialized: dict[str, Any] = {}
    for key, value in document.items():
        normalized_key = "id" if key == "_id" else key
        serialized[normalized_key] = serialize_value(value)
    return serialized


def serialize_value(value: Any) -> Any:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, list):
        return [serialize_value(item) for item in value]
    if isinstance(value, dict):
        return {key: serialize_value(item) for key, item in value.items()}
    return value


def require_user_profile(user_id: str) -> dict[str, Any]:
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=400, detail="Invalid user id format.")

    user = get_user_profiles_collection().find_one({"_id": ObjectId(user_id)})
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
