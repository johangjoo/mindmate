"""원격 메모리 API 엔드포인트를 직접 호출하는 헬퍼.

이 모듈은 로컬 DB 파일 대신 외부 FastAPI 서버의 엔드포인트를 사용한다.

중요한 원칙
1. 함수 이름과 주요 인자는 원격 메모리 API의 의미와 맞춘다.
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
        AUTO_CREATE_USER_PROFILE,
        DEFAULT_USER_ID,
        MEMORY_API_KEY,
        MEMORY_API_BASE_URL,
        MEMORY_API_TIMEOUT_SECONDS,
    )
else:
    from config import (
        AUTO_CREATE_USER_PROFILE,
        DEFAULT_USER_ID,
        MEMORY_API_KEY,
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
    """원격 메모리 API에 UTF-8 JSON 요청을 보내고 응답을 파싱한다.

    JHJ 서버는 사용자별 데이터 API에서 `X-API-Key` 헤더를 요구한다.
    그래서 모든 요청에 같은 헤더를 넣어 둔다.
    공개 API인 `POST /users`, `GET /users`는 이 헤더가 있어도 문제없이 동작한다.
    """

    url = f"{MEMORY_API_BASE_URL}{path}"
    if query:
        query_text = urlencode(query, doseq=True)
        if query_text:
            url = f"{url}?{query_text}"

    request_data = None
    if payload is not None:
        request_data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": "MindMate-RealtimeApp/1.0",
    }
    if MEMORY_API_KEY:
        headers["X-API-Key"] = MEMORY_API_KEY

    request = Request(
        url=url,
        data=request_data,
        headers=headers,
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
    """현재 기본 사용자 프로필만 목록 형태로 돌려준다.

    JHJ 서버의 `GET /users`는 전체 사용자 목록을 반환한다.
    그 엔드포인트는 API key를 노출하지는 않지만, 이름과 나이 같은 공개 프로필은 보일 수 있다.
    `mindmate`는 johangjoo 개인 클라이언트로 쓰는 것이 목적이므로,
    전체 목록 조회는 사용하지 않고 현재 기본 사용자만 반환한다.
    """

    result = _request_json("GET", f"/users/{DEFAULT_USER_ID}")
    if not isinstance(result, dict):
        raise RuntimeError("메모리 API 사용자 조회 응답 형식이 올바르지 않습니다.")
    return [result]


def _find_user_document(user_id: str | None) -> dict[str, Any]:
    """요청받은 user_id를 서버에 직접 확인한다.

    보안을 위해 더 이상 `GET /users` 전체 목록으로 user_name을 역검색하지 않는다.
    다른 사용자의 이름을 넣어도 목록에서 찾아주지 않으므로,
    모델이 우연히 다른 사용자의 공개 프로필을 보게 되는 경로가 닫힌다.
    """

    user_ref = _resolve_user_reference(user_id)

    # 기본 설정은 `johangjoo`처럼 사람이 읽는 user_id를 그대로 쓴다.
    # 그래서 ObjectId처럼 보이는 값뿐 아니라 모든 값에 대해 먼저 직접 조회를 시도한다.
    try:
        result = _request_json("GET", f"/users/{user_ref}")
        if isinstance(result, dict):
            return result
    except RuntimeError:
        return {}
    return {}


def _require_user_id(user_id: str | None) -> str:
    """엔드포인트 호출 전에 실제 user_id 문자열을 확보한다."""

    found = _find_user_document(user_id)
    if not found:
        raise RuntimeError(
            "사용자를 찾지 못했습니다. "
            "자동 사용자 생성은 꺼져 있으므로 MINDMATE_USER_ID와 MINDMATE_API_KEY를 확인하세요."
        )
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
    habit: str | None = None,
) -> dict[str, Any]:
    """원격 메모리 API의 `POST /users` 형식으로 새 사용자 프로필을 생성한다.

    현재 운영 서버에는 기본 사용자 `johangjoo`가 이미 있다.
    실수로 새 사용자를 계속 만들지 않도록 기본값에서는 생성 요청을 막는다.
    정말 새 사용자를 만들어야 할 때만 `.env`에 `AUTO_CREATE_USER_PROFILE=true`를 넣는다.
    """

    if not AUTO_CREATE_USER_PROFILE:
        raise RuntimeError(
            "자동 사용자 생성이 꺼져 있습니다. "
            "기존 사용자 johangjoo와 발급된 API key를 사용하세요."
        )

    payload = {
        "user_name": user_name,
        "age": age,
        "birth_date": birth_date,
        "persona": persona,
        "robot_name": robot_name,
        "job": job,
        "living_info": living_info,
        "location": location,
        "habit": habit,
    }
    return _request_json("POST", "/users", payload=payload)


def get_user_profile(user_id: str | None) -> dict[str, Any]:
    """`GET /users/{user_id}`를 호출한다.

    다른 사용자 목록을 뒤져서 user_name을 user_id로 바꾸는 동작은 하지 않는다.
    현재 클라이언트는 기본 사용자 `johangjoo`의 API key만 가지고 있으므로,
    다른 user_id를 넣으면 서버가 401로 거절한다.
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
    emotion_limit: int = 10,
) -> dict[str, Any]:
    """`GET /users/{user_id}/context`를 호출한다.

    JHJ 서버의 최신 context 응답에는 최근 감정 분석 결과도 포함된다.
    그래서 `emotion_limit`도 함께 넘겨서 서버 기능을 빠뜨리지 않는다.
    """

    resolved_user_id = _require_user_id(user_id)
    query = {
        "interaction_limit": max(1, interaction_limit),
        "diary_limit": max(1, diary_limit),
        "task_limit": max(1, task_limit),
        "emotion_limit": max(1, emotion_limit),
    }
    result = _request_json("GET", f"/users/{resolved_user_id}/context", query=query)
    if not isinstance(result, dict):
        raise RuntimeError("메모리 API context 응답 형식이 올바르지 않습니다.")
    return result


def create_emotion_analysis(
    user_id: str | None,
    period_type: str,
    period_key: str,
    summary: str,
    emotion_overview: str,
    actions: str | None = None,
) -> dict[str, Any]:
    """`POST /users/{user_id}/emotion-analyses`를 호출한다.

    감정 분석 저장은 CJS/JHJ 쪽 분석 파이프라인이 주로 사용할 기능이다.
    그래도 helper에 맞춰 두면 Realtime tool이나 테스트 코드에서도 같은 서버 규칙을 사용할 수 있다.
    """

    resolved_user_id = _require_user_id(user_id)
    payload = {
        "period_type": period_type,
        "period_key": period_key,
        "summary": summary,
        "emotion_overview": emotion_overview,
        "actions": actions,
    }
    result = _request_json("POST", f"/users/{resolved_user_id}/emotion-analyses", payload=payload)
    if not isinstance(result, dict):
        raise RuntimeError("메모리 API emotion analysis 저장 응답 형식이 올바르지 않습니다.")
    return result


def list_emotion_analyses(
    user_id: str | None,
    limit: int = 20,
    period_type: str | None = None,
    period_key: str | None = None,
) -> list[dict[str, Any]]:
    """`GET /users/{user_id}/emotion-analyses`를 호출한다.

    `period_type`은 `day` 또는 `week`를 사용한다.
    `period_key`를 비우면 해당 타입의 최신 결과부터 가져온다.
    """

    resolved_user_id = _require_user_id(user_id)
    query: dict[str, Any] = {"limit": max(1, limit)}
    if period_type:
        query["period_type"] = period_type
    if period_key:
        query["period_key"] = period_key
    result = _request_json("GET", f"/users/{resolved_user_id}/emotion-analyses", query=query)
    if not isinstance(result, list):
        raise RuntimeError("메모리 API emotion analyses 응답 형식이 올바르지 않습니다.")
    return result
