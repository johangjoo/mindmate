from __future__ import annotations

import json
import secrets
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from typing import Literal

from bson import ObjectId
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import ValidationError
from pymongo import ReturnDocument

from server.database import (
    get_emotion_analyses_collection,
    get_diaries_collection,
    ensure_indexes,
    get_interactions_collection,
    get_organize_jobs_collection,
    get_tasks_collection,
    get_users_collection,
    ping_database,
)
from server.schemas import (
    ContextResponse,
    DiaryCreate,
    DiaryResponse,
    EmotionAnalysisCreate,
    EmotionAnalysisResponse,
    InteractionResponse,
    OrganizeJobCreate,
    OrganizeJobResponse,
    OrganizeJobUpdate,
    TaskCreate,
    TaskResponse,
    TextIngestCreate,
    UserCreatedResponse,
    UserProfileCreate,
    UserProfileResponse,
)


app = FastAPI(
    title="Mindmate Server",
    description=(
        "Mindmate 음성 클라이언트가 사용할 로컬 메모리 서버입니다.\n\n"
        "주요 사용 흐름:\n"
        "1. `POST /users`로 사용자 프로필 생성\n"
        "2. 응답으로 받은 `user_id`를 클라이언트 또는 Swagger 테스트에 사용\n"
        "3. `POST /users/{user_id}/ingest-text`로 사용자 발화 원문 저장\n"
        "4. 필요하면 `POST /users/{user_id}/diaries`, `POST /users/{user_id}/tasks`로 일기와 할 일 저장\n"
        "5. `GET /users/{user_id}/context`로 최근 저장 내용을 한 번에 조회\n\n"
        "같은 날짜로 저장하면 기존 문서를 덮어쓰지 않고 텍스트를 이어붙입니다."
    ),
    openapi_tags=[
        {"name": "health", "description": "서버와 MongoDB 연결 상태를 확인합니다."},
        {"name": "users", "description": "사용자 생성 및 사용자 기본 정보 조회 API입니다."},
        {"name": "interactions", "description": "사용자 발화 원문을 날짜별로 저장하고 조회합니다."},
        {"name": "diaries", "description": "사용자 일기 텍스트를 날짜별로 저장하고 조회합니다."},
        {"name": "tasks", "description": "사용자 할 일 텍스트를 날짜별로 저장하고 조회합니다."},
        {"name": "context", "description": "프로필과 최근 대화/일기/할 일을 한 번에 모아서 조회합니다."},
    ],
)
BASE_DIR = Path(__file__).resolve().parent
TEST_USER_FILE = BASE_DIR / "fixtures" / "test_user.json"


@app.on_event("startup")
def startup() -> None:
    ensure_indexes()


def generate_api_key() -> str:
    return "mk_" + secrets.token_hex(32)


def require_api_key(
    user_id: str,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    if x_api_key is None:
        raise HTTPException(status_code=401, detail="API key required. Pass X-API-Key header.")
    user = get_users_collection().find_one({"user_id": user_id})
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.get("api_key") != x_api_key:
        raise HTTPException(status_code=401, detail="Invalid API key.")


@app.get(
    "/health",
    tags=["health"],
    summary="서버 상태 확인",
    description="FastAPI 서버 프로세스가 살아 있는지만 빠르게 확인합니다. 데이터베이스 연결은 검사하지 않습니다.",
)
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(
    "/health/db",
    tags=["health"],
    summary="MongoDB 연결 확인",
    description="MongoDB에 `ping`을 보내 실제 데이터베이스 연결 가능 여부를 확인합니다.",
)
def health_db() -> dict[str, str]:
    try:
        ping_database()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"MongoDB connection failed: {exc}") from exc

    return {"status": "ok", "db": "ok"}


@app.post(
    "/users",
    tags=["users"],
    summary="사용자 프로필 생성",
    description=(
        "새 사용자 프로필을 생성합니다. "
        "응답에 포함된 **`user_id`** 값을 `.env`의 `MINDMATE_USER_ID`에 설정하면 "
        "음성 클라이언트가 이 사용자로 동작합니다."
    ),
    response_description="생성된 사용자 프로필 정보 및 API 키 (이후 재조회 불가)",
    response_model=UserCreatedResponse,
)
def create_user_profile(profile: UserProfileCreate) -> dict[str, Any]:
    users = get_users_collection()
    object_id = ObjectId()
    document = profile.model_dump(mode="json")
    document["_id"] = object_id
    document["user_id"] = str(object_id)
    document["api_key"] = generate_api_key()
    document["created_at"] = now_iso()

    inserted = users.insert_one(document)
    created = users.find_one({"_id": inserted.inserted_id})
    if created is None:
        raise HTTPException(status_code=500, detail="User was inserted but could not be read back.")

    result = serialize_user(created)
    result["api_key"] = created["api_key"]
    return result


@app.post(
    "/users/import-test-file",
    tags=["users"],
    summary="테스트 사용자 파일 불러오기",
    description=(
        "`server/fixtures/test_user.json` 파일을 읽어 테스트용 사용자를 생성합니다. "
        "Swagger에서 빠르게 데모 데이터를 만들고 싶을 때 사용합니다."
    ),
    response_description="생성된 테스트 사용자 프로필 정보",
    response_model=UserProfileResponse,
)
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


@app.get(
    "/users",
    tags=["users"],
    summary="사용자 목록 조회",
    description="저장된 모든 사용자 프로필을 최근 생성 순으로 조회합니다.",
    response_description="사용자 프로필 목록",
    response_model=list[UserProfileResponse],
)
def list_user_profiles() -> list[dict[str, Any]]:
    users = get_users_collection().find().sort("created_at", -1)
    return [serialize_user(user) for user in users]


@app.get(
    "/users/{user_id}",
    tags=["users"],
    summary="특정 사용자 조회",
    description=(
        "`user_id`로 특정 사용자 프로필 1건을 조회합니다. "
        "음성 클라이언트 시작 시 사용자 존재 여부를 확인하는 데도 사용됩니다."
    ),
    response_description="사용자 프로필",
    response_model=UserProfileResponse,
)
def get_user_profile(user_id: str, _: None = Depends(require_api_key)) -> dict[str, Any]:
    return serialize_user(require_user_profile(user_id))


@app.post(
    "/users/{user_id}/ingest-text",
    tags=["interactions"],
    summary="사용자 발화 원문 저장",
    description=(
        "음성 인식으로 얻은 사용자 발화 원문을 날짜별 대화 기록에 추가합니다. "
        "같은 날짜로 여러 번 호출하면 `conversation_text` 뒤에 줄바꿈으로 누적됩니다. "
        "저장 형식: `[ISO시각] USER: 발화내용`"
    ),
    response_description="저장 또는 갱신된 날짜별 대화 문서",
    response_model=InteractionResponse,
)
def ingest_text(user_id: str, payload: TextIngestCreate, _: None = Depends(require_api_key)) -> dict[str, Any]:
    require_user_profile(user_id)
    interaction_date = resolve_interaction_date(payload.interaction_date)
    return append_interaction_text(
        user_id=user_id,
        interaction_date=interaction_date,
        text_chunk=payload.raw_text,
    )


@app.get(
    "/users/{user_id}/interactions",
    tags=["interactions"],
    summary="대화 기록 조회",
    description=(
        "사용자 대화 원문을 조회합니다. `interaction_date`를 넣으면 특정 날짜만, 비우면 최근 기록 여러 건을 조회합니다."
    ),
    response_description="날짜별 대화 문서 목록",
    response_model=list[InteractionResponse],
)
def list_interactions(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100, description="조회할 최대 문서 수입니다."),
    interaction_date: date | None = Query(
        default=None,
        description="특정 날짜만 조회하고 싶을 때 사용합니다. YYYY-MM-DD 형식입니다.",
    ),
    _: None = Depends(require_api_key),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if interaction_date:
        query["interaction_date"] = interaction_date.isoformat()

    interactions = get_interactions_collection().find(query).sort("interaction_date", -1).limit(limit)
    return [serialize_document(item) for item in interactions]


@app.post(
    "/users/{user_id}/diaries",
    tags=["diaries"],
    summary="일기 저장",
    description=(
        "사용자의 일기 텍스트를 날짜별 문서에 추가합니다. "
        "같은 날짜로 여러 번 저장하면 `diary_text` 뒤에 이어붙습니다. "
        "저장 형식: `[ISO시각] DIARY: 내용`"
    ),
    response_description="저장 또는 갱신된 날짜별 일기 문서",
    response_model=DiaryResponse,
)
def create_diary(user_id: str, payload: DiaryCreate, _: None = Depends(require_api_key)) -> dict[str, Any]:
    require_user_profile(user_id)
    diary_date = resolve_diary_date(payload.diary_date)
    return append_diary_text(
        user_id=user_id,
        diary_date=diary_date,
        text_chunk=payload.diary_text,
    )


@app.get(
    "/users/{user_id}/diaries",
    tags=["diaries"],
    summary="일기 조회",
    description="사용자의 일기 문서를 조회합니다. 날짜를 지정하면 그날 일기만 가져옵니다.",
    response_description="날짜별 일기 문서 목록",
    response_model=list[DiaryResponse],
)
def list_diaries(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100, description="조회할 최대 문서 수입니다."),
    diary_date: date | None = Query(
        default=None,
        description="특정 날짜의 일기만 조회할 때 사용합니다. YYYY-MM-DD 형식입니다.",
    ),
    _: None = Depends(require_api_key),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if diary_date:
        query["diary_date"] = diary_date.isoformat()

    diaries = get_diaries_collection().find(query).sort("diary_date", -1).limit(limit)
    return [serialize_document(item) for item in diaries]


@app.post(
    "/users/{user_id}/tasks",
    tags=["tasks"],
    summary="할 일 저장",
    description=(
        "사용자의 할 일 텍스트를 날짜별 문서에 추가합니다. "
        "같은 날짜로 여러 번 저장하면 `task_text` 뒤에 이어붙습니다. "
        "저장 형식: `[ISO시각] TASK: 내용`"
    ),
    response_description="저장 또는 갱신된 날짜별 할 일 문서",
    response_model=TaskResponse,
)
def create_task(user_id: str, payload: TaskCreate, _: None = Depends(require_api_key)) -> dict[str, Any]:
    require_user_profile(user_id)
    task_date = resolve_task_date(payload.task_date)
    return append_task_text(
        user_id=user_id,
        task_date=task_date,
        text_chunk=payload.task_text,
    )


@app.get(
    "/users/{user_id}/tasks",
    tags=["tasks"],
    summary="할 일 조회",
    description="사용자의 할 일 문서를 조회합니다. 날짜를 지정하면 그날 할 일만 가져옵니다.",
    response_description="날짜별 할 일 문서 목록",
    response_model=list[TaskResponse],
)
def list_tasks(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100, description="조회할 최대 문서 수입니다."),
    task_date: date | None = Query(
        default=None,
        description="특정 날짜의 할 일만 조회할 때 사용합니다. YYYY-MM-DD 형식입니다.",
    ),
    _: None = Depends(require_api_key),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if task_date:
        query["task_date"] = task_date.isoformat()

    tasks = get_tasks_collection().find(query).sort("task_date", -1).limit(limit)
    return [serialize_document(item) for item in tasks]


@app.post(
    "/users/{user_id}/emotion-analyses",
    tags=["context"],
    summary="감정 분석 저장",
    description=(
        "사용자별 기간 단위 감정 분석 결과를 저장합니다. "
        "같은 `period_type` + `period_key` 조합으로 다시 저장하면 기존 문서를 **덮어씁니다** (upsert). "
        "인덱스: `(user_id, period_type, period_key)` unique."
    ),
    response_description="저장 또는 갱신된 감정 분석 문서",
    response_model=EmotionAnalysisResponse,
)
def create_emotion_analysis(user_id: str, payload: EmotionAnalysisCreate, _: None = Depends(require_api_key)) -> dict[str, Any]:
    require_user_profile(user_id)
    return upsert_emotion_analysis(
        user_id=user_id,
        period_type=payload.period_type,
        period_key=payload.period_key,
        summary=payload.summary,
        emotion_overview=payload.emotion_overview,
        actions=payload.actions,
    )


@app.get(
    "/users/{user_id}/emotion-analyses",
    tags=["context"],
    summary="감정 분석 조회",
    description=(
        "사용자의 감정 분석 문서를 조회합니다. `period_type`·`period_key`를 지정하면 "
        "원하는 기간의 결과만 가져올 수 있습니다. "
        "최신 결과를 가져오려면 `period_type`을 지정하고 `limit=1`로 조회하세요."
    ),
    response_description="감정 분석 문서 목록",
    response_model=list[EmotionAnalysisResponse],
)
def list_emotion_analyses(
    user_id: str,
    limit: int = Query(default=20, ge=1, le=100, description="조회할 최대 문서 수입니다."),
    period_type: Literal["day", "week"] | None = Query(
        default=None,
        description="day 또는 week 중 하나를 지정합니다.",
    ),
    period_key: str | None = Query(
        default=None,
        description="특정 기간 키만 조회하고 싶을 때 사용합니다.",
    ),
    _: None = Depends(require_api_key),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    query: dict[str, Any] = {"user_id": user_id}
    if period_type:
        query["period_type"] = period_type
    if period_key:
        query["period_key"] = period_key

    emotion_analyses = (
        get_emotion_analyses_collection()
        .find(query)
        .sort([("period_type", 1), ("period_key", -1)])
        .limit(limit)
    )
    return [serialize_document(item) for item in emotion_analyses]


@app.get(
    "/users/{user_id}/context",
    tags=["context"],
    summary="사용자 통합 컨텍스트 조회",
    description=(
        "사용자 프로필과 최근 대화·일기·할 일·감정 분석을 한 번에 조회합니다. "
        "음성 클라이언트가 세션 시작 전 컨텍스트를 한 번에 모아올 때 사용합니다. "
        "각 `*_limit` 파라미터로 포함할 문서 수를 조절할 수 있습니다."
    ),
    response_description="사용자 프로필과 최근 기록 묶음",
    response_model=ContextResponse,
)
def get_user_context(
    user_id: str,
    _: None = Depends(require_api_key),
    interaction_limit: int = Query(
        default=10,
        ge=1,
        le=50,
        description="최근 대화 문서를 몇 건까지 포함할지 정합니다.",
    ),
    diary_limit: int = Query(
        default=10,
        ge=1,
        le=50,
        description="최근 일기 문서를 몇 건까지 포함할지 정합니다.",
    ),
    task_limit: int = Query(
        default=10,
        ge=1,
        le=50,
        description="최근 할 일 문서를 몇 건까지 포함할지 정합니다.",
    ),
    emotion_limit: int = Query(
        default=10,
        ge=1,
        le=50,
        description="최근 감정 분석 문서를 몇 건까지 포함할지 정합니다.",
    ),
) -> dict[str, Any]:
    profile = serialize_user(require_user_profile(user_id))
    interactions = list_interactions(user_id=user_id, limit=interaction_limit, interaction_date=None, _=None)
    diaries = list_diaries(user_id=user_id, limit=diary_limit, diary_date=None, _=None)
    tasks = list_tasks(user_id=user_id, limit=task_limit, task_date=None, _=None)
    emotion_analyses = list_emotion_analyses(
        user_id=user_id,
        limit=emotion_limit,
        period_type=None,
        period_key=None,
        _=None,
    )

    return {
        "user": profile,
        "recent_interactions": interactions,
        "recent_diaries": diaries,
        "recent_tasks": tasks,
        "recent_emotion_analyses": emotion_analyses,
    }


def serialize_organize_job(document: dict[str, Any]) -> dict[str, Any]:
    """organize_jobs 문서를 응답 형식으로 변환."""
    created_at = document.get("created_at")
    updated_at = document.get("updated_at")
    return {
        "job_id": str(document["_id"]),
        "user_id": document.get("user_id", ""),
        "interaction_date": document.get("interaction_date", ""),
        "transcript": document.get("transcript", ""),
        "status": document.get("status", "pending"),
        "created_at": created_at.isoformat() if isinstance(created_at, datetime) else (created_at or ""),
        "updated_at": updated_at.isoformat() if isinstance(updated_at, datetime) else (updated_at or ""),
        "error": document.get("error"),
    }


@app.post(
    "/users/{user_id}/organize-jobs",
    tags=["organize"],
    summary="organize 잡 등록",
    description=(
        "라즈베리파이 세션이 종료되면 호출한다. "
        "원문(transcript)을 큐에 적재해 두면 PC 워커가 폴링해 가져가 OpenAI 분석 후 "
        "diaries / tasks 컬렉션에 저장한다. 상태는 pending으로 시작한다."
    ),
    response_description="등록된 잡 정보",
    response_model=OrganizeJobResponse,
)
def create_organize_job(
    user_id: str,
    payload: OrganizeJobCreate,
    _: None = Depends(require_api_key),
) -> dict[str, Any]:
    require_user_profile(user_id)
    if not payload.transcript.strip():
        raise HTTPException(status_code=400, detail="transcript가 비어있습니다.")

    now = datetime.now(timezone.utc)
    document = {
        "_id": ObjectId(),
        "user_id": user_id,
        "interaction_date": payload.interaction_date,
        "transcript": payload.transcript,
        "status": "pending",
        "created_at": now,
        "updated_at": now,
        "error": None,
    }
    get_organize_jobs_collection().insert_one(document)
    return serialize_organize_job(document)


@app.get(
    "/users/{user_id}/organize-jobs",
    tags=["organize"],
    summary="organize 잡 조회",
    description=(
        "PC 워커가 처리할 잡을 가져갈 때 호출한다. "
        "기본은 status=pending인 잡을 오래된 순으로 limit개 반환한다."
    ),
    response_description="조건에 맞는 잡 목록",
    response_model=list[OrganizeJobResponse],
)
def list_organize_jobs(
    user_id: str,
    status: str = Query(default="pending", description="조회할 잡 상태. pending / done / failed."),
    limit: int = Query(default=10, ge=1, le=100, description="조회할 최대 잡 수."),
    _: None = Depends(require_api_key),
) -> list[dict[str, Any]]:
    require_user_profile(user_id)
    cursor = (
        get_organize_jobs_collection()
        .find({"user_id": user_id, "status": status})
        .sort("created_at", 1)
        .limit(limit)
    )
    return [serialize_organize_job(item) for item in cursor]


@app.patch(
    "/users/{user_id}/organize-jobs/{job_id}",
    tags=["organize"],
    summary="organize 잡 상태 갱신",
    description=(
        "PC 워커가 처리 결과를 보고할 때 호출한다. "
        "status는 done 또는 failed 중 하나여야 한다."
    ),
    response_description="갱신된 잡 정보",
    response_model=OrganizeJobResponse,
)
def update_organize_job(
    user_id: str,
    job_id: str,
    payload: OrganizeJobUpdate,
    _: None = Depends(require_api_key),
) -> dict[str, Any]:
    require_user_profile(user_id)
    if payload.status not in ("done", "failed"):
        raise HTTPException(status_code=400, detail="status는 done 또는 failed만 허용됩니다.")
    try:
        object_id = ObjectId(job_id)
    except Exception:
        raise HTTPException(status_code=400, detail="job_id 형식이 올바르지 않습니다.")

    collection = get_organize_jobs_collection()
    updated = collection.find_one_and_update(
        {"_id": object_id, "user_id": user_id},
        {
            "$set": {
                "status": payload.status,
                "error": payload.error,
                "updated_at": datetime.now(timezone.utc),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="잡을 찾을 수 없습니다.")
    return serialize_organize_job(updated)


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


def upsert_emotion_analysis(
    user_id: str,
    period_type: Literal["day", "week"],
    period_key: str,
    summary: str,
    emotion_overview: str,
    actions: str | None,
) -> dict[str, Any]:
    emotion_analyses = get_emotion_analyses_collection()
    existing = emotion_analyses.find_one(
        {
            "user_id": user_id,
            "period_type": period_type,
            "period_key": period_key,
        }
    )

    if existing is None:
        object_id = ObjectId()
        document = {
            "_id": object_id,
            "user_id": user_id,
            "period_type": period_type,
            "period_key": period_key,
            "summary": summary,
            "emotion_overview": emotion_overview,
            "actions": actions,
        }
        emotion_analyses.insert_one(document)
        created = emotion_analyses.find_one({"_id": object_id})
    else:
        emotion_analyses.update_one(
            {"_id": existing["_id"]},
            {
                "$set": {
                    "summary": summary,
                    "emotion_overview": emotion_overview,
                    "actions": actions,
                }
            },
        )
        created = emotion_analyses.find_one({"_id": existing["_id"]})

    if created is None:
        raise HTTPException(status_code=500, detail="Emotion analysis was stored but could not be read back.")
    return serialize_document(created)


def serialize_user(document: dict[str, Any]) -> dict[str, Any]:
    serialized = serialize_document(document)
    serialized.pop("id", None)
    serialized.pop("api_key", None)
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


def resolve_interaction_date(interaction_date: date | None) -> str:
    if interaction_date is not None:
        return interaction_date.isoformat()
    return datetime.now(timezone.utc).date().isoformat()


def resolve_task_date(task_date: date | None) -> str:
    if task_date is not None:
        return task_date.isoformat()
    return datetime.now(timezone.utc).date().isoformat()


def resolve_diary_date(diary_date: date | None) -> str:
    if diary_date is not None:
        return diary_date.isoformat()
    return datetime.now(timezone.utc).date().isoformat()


def merge_conversation_text(existing_text: str, new_text: str) -> str:
    if not existing_text:
        return new_text
    return f"{existing_text}\n{new_text}"
