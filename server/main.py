from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from bson import ObjectId
from fastapi import FastAPI, HTTPException, Query
from pydantic import ValidationError

from server.database import (
    get_diaries_collection,
    ensure_indexes,
    get_interactions_collection,
    get_tasks_collection,
    get_users_collection,
    ping_database,
)
from server.schemas import (
    DiaryCreate,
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
    users = get_users_collection()
    object_id = ObjectId()
    document = profile.model_dump(mode="json")
    document["_id"] = object_id
    document["user_id"] = str(object_id)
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
    users = get_users_collection().find().sort("created_at", -1)
    return [serialize_user(user) for user in users]


@app.get("/users/{user_id}")
def get_user_profile(user_id: str) -> dict[str, Any]:
    return serialize_user(require_user_profile(user_id))


@app.post("/users/{user_id}/ingest-text")
def ingest_text(user_id: str, payload: TextIngestCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    created_at = datetime.now(timezone.utc)
    interaction_date = resolve_interaction_date(payload.interaction_date, created_at)
    text_chunk = format_conversation_line(created_at, "USER", payload.raw_text)

    return append_interaction_text(
        user_id=user_id,
        interaction_date=interaction_date,
        text_chunk=text_chunk,
    )


@app.get("/users/{user_id}/interactions")
def list_interactions(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    interaction_date: date | None = None,
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if interaction_date:
        query["interaction_date"] = interaction_date.isoformat()

    interactions = get_interactions_collection().find(query).sort("interaction_date", -1).limit(limit)
    return [serialize_document(item) for item in interactions]


@app.post("/users/{user_id}/diaries")
def create_diary(user_id: str, payload: DiaryCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    created_at = datetime.now(timezone.utc)
    diary_date = resolve_diary_date(payload.diary_date, created_at)
    text_chunk = format_diary_line(created_at, payload.diary_text)

    return append_diary_text(
        user_id=user_id,
        diary_date=diary_date,
        text_chunk=text_chunk,
    )


@app.get("/users/{user_id}/diaries")
def list_diaries(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    diary_date: date | None = None,
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if diary_date:
        query["diary_date"] = diary_date.isoformat()

    diaries = get_diaries_collection().find(query).sort("diary_date", -1).limit(limit)
    return [serialize_document(item) for item in diaries]


@app.post("/users/{user_id}/tasks")
def create_task(user_id: str, payload: TaskCreate) -> dict[str, Any]:
    require_user_profile(user_id)
    created_at = datetime.now(timezone.utc)
    task_date = resolve_task_date(payload.task_date, created_at)
    text_chunk = format_task_line(created_at, payload.task_text)

    return append_task_text(
        user_id=user_id,
        task_date=task_date,
        text_chunk=text_chunk,
    )


@app.get("/users/{user_id}/tasks")
def list_tasks(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    task_date: date | None = None,
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if task_date:
        query["task_date"] = task_date.isoformat()

    tasks = get_tasks_collection().find(query).sort("task_date", -1).limit(limit)
    return [serialize_document(item) for item in tasks]


@app.get("/users/{user_id}/context")
def get_user_context(
    user_id: str,
    interaction_limit: int = Query(default=10, ge=1, le=50),
    diary_limit: int = Query(default=10, ge=1, le=50),
    task_limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    profile = serialize_user(require_user_profile(user_id))
    interactions = list_interactions(user_id=user_id, limit=interaction_limit, interaction_date=None)
    diaries = list_diaries(user_id=user_id, limit=diary_limit, diary_date=None)
    tasks = list_tasks(user_id=user_id, limit=task_limit, task_date=None)

    return {
        "user": profile,
        "recent_interactions": interactions,
        "recent_diaries": diaries,
        "recent_tasks": tasks,
    }


def append_interaction_text(
    user_id: str,
    interaction_date: str,
    text_chunk: str,
) -> dict[str, Any]:
    interactions = get_interactions_collection()
    existing = interactions.find_one({"user_id": user_id, "interaction_date": interaction_date})

    if existing is None:
        object_id = ObjectId()
        document = {
            "_id": object_id,
            "user_id": user_id,
            "interaction_date": interaction_date,
            "conversation_text": text_chunk,
        }
        interactions.insert_one(document)
        created = interactions.find_one({"_id": object_id})
    else:
        updated_text = merge_conversation_text(existing.get("conversation_text", ""), text_chunk)
        interactions.update_one(
            {"_id": existing["_id"]},
            {
                "$set": {
                    "conversation_text": updated_text,
                },
                "$unset": {
                    "entry_count": "",
                    "created_at": "",
                    "last_updated_at": "",
                },
            },
        )
        created = interactions.find_one({"_id": existing["_id"]})

    if created is None:
        raise HTTPException(status_code=500, detail="Interaction was stored but could not be read back.")
    return serialize_document(created)


def append_task_text(
    user_id: str,
    task_date: str,
    text_chunk: str,
) -> dict[str, Any]:
    tasks = get_tasks_collection()
    existing = tasks.find_one({"user_id": user_id, "task_date": task_date})

    if existing is None:
        object_id = ObjectId()
        document = {
            "_id": object_id,
            "user_id": user_id,
            "task_date": task_date,
            "task_text": text_chunk,
        }
        tasks.insert_one(document)
        created = tasks.find_one({"_id": object_id})
    else:
        updated_text = merge_conversation_text(existing.get("task_text", ""), text_chunk)
        tasks.update_one(
            {"_id": existing["_id"]},
            {
                "$set": {
                    "task_text": updated_text,
                },
                "$unset": {
                    "entry_count": "",
                    "created_at": "",
                    "last_updated_at": "",
                },
            },
        )
        created = tasks.find_one({"_id": existing["_id"]})

    if created is None:
        raise HTTPException(status_code=500, detail="Task was stored but could not be read back.")
    return serialize_document(created)


def append_diary_text(
    user_id: str,
    diary_date: str,
    text_chunk: str,
) -> dict[str, Any]:
    diaries = get_diaries_collection()
    existing = diaries.find_one({"user_id": user_id, "diary_date": diary_date})

    if existing is None:
        object_id = ObjectId()
        document = {
            "_id": object_id,
            "user_id": user_id,
            "diary_date": diary_date,
            "diary_text": text_chunk,
        }
        diaries.insert_one(document)
        created = diaries.find_one({"_id": object_id})
    else:
        updated_text = merge_conversation_text(existing.get("diary_text", ""), text_chunk)
        diaries.update_one(
            {"_id": existing["_id"]},
            {
                "$set": {
                    "diary_text": updated_text,
                },
                "$unset": {
                    "entry_count": "",
                    "created_at": "",
                    "last_updated_at": "",
                },
            },
        )
        created = diaries.find_one({"_id": existing["_id"]})

    if created is None:
        raise HTTPException(status_code=500, detail="Diary was stored but could not be read back.")
    return serialize_document(created)


def serialize_user(document: dict[str, Any]) -> dict[str, Any]:
    serialized = serialize_document(document)
    serialized.pop("id", None)
    return serialized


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
    user = get_users_collection().find_one({"user_id": user_id})
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_interaction_date(interaction_date: date | None, created_at: datetime) -> str:
    if interaction_date is not None:
        return interaction_date.isoformat()
    return created_at.date().isoformat()


def resolve_task_date(task_date: date | None, created_at: datetime) -> str:
    if task_date is not None:
        return task_date.isoformat()
    return created_at.date().isoformat()


def resolve_diary_date(diary_date: date | None, created_at: datetime) -> str:
    if diary_date is not None:
        return diary_date.isoformat()
    return created_at.date().isoformat()


def format_conversation_line(created_at: datetime, speaker: str, content: str) -> str:
    return f"[{created_at.isoformat()}] {speaker}: {content}"


def format_task_line(created_at: datetime, content: str) -> str:
    return f"[{created_at.isoformat()}] TASK: {content}"


def format_diary_line(created_at: datetime, content: str) -> str:
    return f"[{created_at.isoformat()}] DIARY: {content}"


def merge_conversation_text(existing_text: str, new_text: str) -> str:
    if not existing_text:
        return new_text
    return f"{existing_text}\n{new_text}"
