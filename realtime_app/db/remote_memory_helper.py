"""원격 메모리 API를 JHJ 서버 확정 스키마 그대로 호출하는 헬퍼.

이 모듈은 `mindmate/realtime_app`가 로컬 DB 파일 대신
외부 FastAPI 서버의 엔드포인트를 직접 사용하도록 만든다.

중요한 원칙
1. 함수 이름과 주요 인자는 JHJ 서버 엔드포인트 의미와 맞춘다.
2. 응답 형태도 가능한 한 서버 응답을 그대로 돌려준다.
3. 클라이언트 편의를 위해 `user_id` 자리에 `user_name`을 넣어도
   내부에서 사용자 목록을 조회해 실제 `user_id`로 해석해 준다.
4. 서버에 없는 기능은 이 모듈에서 임의로 새 구조를 만들지 않는다.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

if __package__ and "." in __package__:
    from ..config import (
        DEFAULT_USER_ID,
        MEMORY_API_BASE_URL,
        MEMORY_API_TIMEOUT_SECONDS,
    )
else:
    from config import (
        DEFAULT_USER_ID,
        MEMORY_API_BASE_URL,
        MEMORY_API_TIMEOUT_SECONDS,
    )


_OBJECT_ID_PATTERN = re.compile(r"^[0-9a-fA-F]{24}$")
_SESSION_ID_DATE_PATTERN = re.compile(r"^sess_(\d{4})(\d{2})(\d{2})$")
_DATE_COMPACT_PATTERN = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DATE_TEXT_PATTERN = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _resolve_user_reference(user_id: str | None) -> str:
    """비어 있는 사용자 참조는 기본 사용자 키로 치환한다."""

    value = (user_id or "").strip()
    return value or DEFAULT_USER_ID


def _resolve_date_text(date_text: str | None) -> str:
    """입력 문자열에서 서버가 기대하는 YYYY-MM-DD 날짜를 만든다."""

    raw = (date_text or "").strip()
    if raw:
        for pattern in (_SESSION_ID_DATE_PATTERN, _DATE_COMPACT_PATTERN, _DATE_TEXT_PATTERN):
            matched = pattern.fullmatch(raw)
            if matched:
                year, month, day = matched.groups()
                return f"{year}-{month}-{day}"
    return date.today().isoformat()


def _request_json(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    query: dict[str, Any] | None = None,
) -> Any:
    """원격 메모리 API에 UTF-8 JSON 요청을 보내고 응답을 파싱한다."""

    url = f"{MEMORY_API_BASE_URL}{path}"
    if query:
        query_text = urlencode(query, doseq=True)
        if query_text:
            url = f"{url}?{query_text}"

    request_data = None
    if payload is not None:
        request_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    request = Request(
        url=url,
        data=request_data,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": "MindMate-RealtimeApp/1.0",
        },
        method=method,
    )

    try:
        with urlopen(request, timeout=MEMORY_API_TIMEOUT_SECONDS) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"메모리 API 요청 실패: {exc.code} {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"메모리 API 접속 실패: {exc}") from exc

    if not body.strip():
        return {}
    return json.loads(body)


def list_user_profiles() -> list[dict[str, Any]]:
    """`GET /users`를 호출해 전체 사용자 목록을 가져온다."""

    result = _request_json("GET", "/users")
    if not isinstance(result, list):
        raise RuntimeError("메모리 API /users 응답 형식이 올바르지 않습니다.")
    return result


def _find_user_document(user_id: str | None) -> dict[str, Any]:
    """실제 user_id 또는 user_name 둘 중 어느 쪽이 와도 사용자 문서를 찾는다."""

    user_ref = _resolve_user_reference(user_id)
    if _OBJECT_ID_PATTERN.fullmatch(user_ref):
        try:
            result = _request_json("GET", f"/users/{user_ref}")
            if isinstance(result, dict):
                return result
        except RuntimeError:
            pass

    for user in list_user_profiles():
        if user.get("user_id") == user_ref or user.get("user_name") == user_ref:
            return user
    return {}


def _require_user_id(user_id: str | None) -> str:
    """엔드포인트 호출 전에 실제 user_id 문자열을 확보한다."""

    found = _find_user_document(user_id)
    if not found:
        raise RuntimeError("사용자를 찾지 못했습니다. 먼저 create_user_profile로 사용자를 생성하세요.")
    resolved_user_id = str(found.get("user_id", "")).strip()
    if not resolved_user_id:
        raise RuntimeError("사용자 문서에 user_id가 없습니다.")
    return resolved_user_id


def create_user_profile(
    user_name: str,
    age: int | None = None,
    birth_date: str | None = None,
    persona: str | None = None,
    robot_name: str | None = None,
    job: str | None = None,
    living_info: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """`POST /users` 스키마 그대로 새 사용자 프로필을 생성한다."""

    payload = {
        "user_name": user_name,
        "age": age,
        "birth_date": birth_date,
        "persona": persona,
        "robot_name": robot_name,
        "job": job,
        "living_info": living_info,
        "location": location,
    }
    return _request_json("POST", "/users", payload=payload)


def get_user_profile(user_id: str | None) -> dict[str, Any]:
    """`GET /users/{user_id}`를 호출한다.

    편의를 위해 user_name이 들어와도 실제 user_id를 찾아서 처리한다.
    """

    resolved_user_id = _require_user_id(user_id)
    result = _request_json("GET", f"/users/{resolved_user_id}")
    if not isinstance(result, dict):
        raise RuntimeError("메모리 API 사용자 조회 응답 형식이 올바르지 않습니다.")
    return result


def ingest_text(
    user_id: str | None,
    raw_text: str,
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """`POST /users/{user_id}/ingest-text` 스키마 그대로 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    payload = {
        "interaction_date": _resolve_date_text(interaction_date),
        "raw_text": raw_text,
    }
    return _request_json("POST", f"/users/{resolved_user_id}/ingest-text", payload=payload)


def list_interactions(
    user_id: str | None,
    limit: int = 20,
    interaction_date: str | None = None,
) -> list[dict[str, Any]]:
    """`GET /users/{user_id}/interactions`를 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    query: dict[str, Any] = {"limit": max(1, limit)}
    if interaction_date:
        query["interaction_date"] = _resolve_date_text(interaction_date)
    result = _request_json("GET", f"/users/{resolved_user_id}/interactions", query=query)
    if not isinstance(result, list):
        raise RuntimeError("메모리 API interactions 응답 형식이 올바르지 않습니다.")
    return result


def create_diary(
    user_id: str | None,
    diary_text: str,
    diary_date: str | None = None,
) -> dict[str, Any]:
    """`POST /users/{user_id}/diaries` 스키마 그대로 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    payload = {
        "diary_date": _resolve_date_text(diary_date),
        "diary_text": diary_text,
    }
    return _request_json("POST", f"/users/{resolved_user_id}/diaries", payload=payload)


def list_diaries(
    user_id: str | None,
    limit: int = 20,
    diary_date: str | None = None,
) -> list[dict[str, Any]]:
    """`GET /users/{user_id}/diaries`를 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    query: dict[str, Any] = {"limit": max(1, limit)}
    if diary_date:
        query["diary_date"] = _resolve_date_text(diary_date)
    result = _request_json("GET", f"/users/{resolved_user_id}/diaries", query=query)
    if not isinstance(result, list):
        raise RuntimeError("메모리 API diaries 응답 형식이 올바르지 않습니다.")
    return result


def create_task(
    user_id: str | None,
    task_text: str,
    task_date: str | None = None,
) -> dict[str, Any]:
    """`POST /users/{user_id}/tasks` 스키마 그대로 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    payload = {
        "task_date": _resolve_date_text(task_date),
        "task_text": task_text,
    }
    return _request_json("POST", f"/users/{resolved_user_id}/tasks", payload=payload)


def list_tasks(
    user_id: str | None,
    limit: int = 20,
    task_date: str | None = None,
) -> list[dict[str, Any]]:
    """`GET /users/{user_id}/tasks`를 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    query: dict[str, Any] = {"limit": max(1, limit)}
    if task_date:
        query["task_date"] = _resolve_date_text(task_date)
    result = _request_json("GET", f"/users/{resolved_user_id}/tasks", query=query)
    if not isinstance(result, list):
        raise RuntimeError("메모리 API tasks 응답 형식이 올바르지 않습니다.")
    return result


def get_user_context(
    user_id: str | None,
    interaction_limit: int = 10,
    diary_limit: int = 10,
    task_limit: int = 10,
) -> dict[str, Any]:
    """`GET /users/{user_id}/context`를 호출한다."""

    resolved_user_id = _require_user_id(user_id)
    query = {
        "interaction_limit": max(1, interaction_limit),
        "diary_limit": max(1, diary_limit),
        "task_limit": max(1, task_limit),
    }
    result = _request_json("GET", f"/users/{resolved_user_id}/context", query=query)
    if not isinstance(result, dict):
        raise RuntimeError("메모리 API context 응답 형식이 올바르지 않습니다.")
    return result
