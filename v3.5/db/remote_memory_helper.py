"""V3.5 기기의 사용자별 일정·기억 서버 클라이언트."""
from __future__ import annotations

from datetime import date
import json
import os
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from config import DEFAULT_USER_ID, MEMORY_API_BASE_URL, MEMORY_API_KEY


_SESSION_ID_DATE_PATTERN = re.compile(r"^sess_(\d{4})(\d{2})(\d{2})$")
_DATE_COMPACT_PATTERN = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DATE_TEXT_PATTERN = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


class MemoryApiError(RuntimeError):
    """원격 메모리 API의 HTTP 상태 코드와 응답 본문을 함께 보관하는 예외."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"메모리 API 요청 실패: {status_code} {detail}")


def _resolve_user_reference(user_id: str | None) -> str:
    """비어 있는 사용자 ID를 현재 환경 설정의 사용자 ID로 채운다."""

    value = (user_id or "").strip()
    return value or DEFAULT_USER_ID


def _require_configured_user_reference(user_id: str | None) -> str:
    """API 호출에 사용할 사용자 ID가 비어 있지 않은지 확인한다."""

    user_ref = _resolve_user_reference(user_id)
    if not user_ref:
        raise RuntimeError(
            "MINDMATE_USER_ID가 설정되지 않았습니다. "
            "사용자 생성 응답으로 받은 user_id를 .env에 넣어 주세요."
        )
    return user_ref


def _require_memory_api_key() -> None:
    """보호된 API를 호출하기 전에 사용자 API key 설정을 확인한다."""

    if not MEMORY_API_KEY:
        raise RuntimeError(
            "MINDMATE_API_KEY가 설정되지 않았습니다. "
            "사용자 생성 응답으로 받은 api_key를 .env에 넣어 주세요."
        )


def _resolve_date_text(date_text: str | None) -> str:
    """여러 날짜 표현을 서버가 받는 YYYY-MM-DD 문자열로 통일한다."""

    raw = (date_text or "").strip()
    if raw:
        for pattern in (_SESSION_ID_DATE_PATTERN, _DATE_COMPACT_PATTERN, _DATE_TEXT_PATTERN):
            matched = pattern.fullmatch(raw)
            if matched:
                year, month, day = matched.groups()
                return f"{year}-{month}-{day}"
    return date.today().isoformat()


def _user_path(user_id: str, suffix: str = "") -> str:
    """사용자 ID를 URL 경로 조각으로 안전하게 인코딩한다."""

    return f"/users/{quote(user_id, safe='')}{suffix}"


def _request_json(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    query: dict[str, Any] | None = None,
) -> Any:
    """UTF-8 JSON 요청을 보내고 JSON 응답을 파이썬 값으로 파싱한다."""

    if not MEMORY_API_BASE_URL:
        raise RuntimeError("MINDMATE_SERVER_URL이 설정되지 않았습니다.")
    timeout = int(os.environ.get("MEMORY_API_TIMEOUT_SECONDS", "10"))
    url = f"{MEMORY_API_BASE_URL}{path}"
    if query:
        query_text = urlencode(
            {key: value for key, value in query.items() if value is not None},
            doseq=True,
        )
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

    request = Request(url=url, data=request_data, headers=headers, method=method)

    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise MemoryApiError(exc.code, detail) from exc
    except URLError as exc:
        raise RuntimeError(f"메모리 API 접속 실패: {exc}") from exc

    if not body.strip():
        return {}
    return json.loads(body)


def _require_dict(value: Any, label: str) -> dict[str, Any]:
    """응답이 딕셔너리인지 확인하고 타입 힌트가 맞는 값으로 돌려준다."""

    if not isinstance(value, dict):
        raise RuntimeError(f"메모리 API {label} 응답 형식이 올바르지 않습니다.")
    return value


def _require_list(value: Any, label: str) -> list[dict[str, Any]]:
    """응답이 딕셔너리 리스트인지 확인한다."""

    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise RuntimeError(f"메모리 API {label} 응답 형식이 올바르지 않습니다.")
    return value


def _normalize_turn(role: str, text: str) -> dict[str, str]:
    """세션 저장용 발화 한 건을 서버 스키마에 맞춘다."""

    normalized_role = (role or "").strip().lower()
    if normalized_role not in {"user", "assistant"}:
        normalized_role = "user"

    normalized_text = str(text or "").strip()
    if not normalized_text:
        raise ValueError("세션에 저장할 발화 내용이 비어 있습니다.")

    return {"role": normalized_role, "text": normalized_text}


def _parse_transcript_turns(transcript: str) -> list[dict[str, str]]:
    """`USER:`와 `ASSISTANT:` 접두사가 붙은 원문을 turn 목록으로 바꾼다."""

    turns: list[dict[str, str]] = []
    fallback_lines: list[str] = []
    for raw_line in str(transcript or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue

        upper_line = line.upper()
        if upper_line.startswith("USER:"):
            turns.append(_normalize_turn("user", line.split(":", 1)[1]))
        elif upper_line.startswith("ASSISTANT:"):
            turns.append(_normalize_turn("assistant", line.split(":", 1)[1]))
        else:
            fallback_lines.append(line)

    if turns:
        if fallback_lines:
            turns.append(_normalize_turn("user", "\n".join(fallback_lines)))
        return turns
    if fallback_lines:
        return [_normalize_turn("user", "\n".join(fallback_lines))]
    return []


def _find_user_document(user_id: str | None) -> dict[str, Any]:
    """현재 API key로 접근 가능한 사용자 프로필을 서버에서 직접 확인한다."""

    _require_memory_api_key()
    user_ref = _require_configured_user_reference(user_id)

    try:
        return _require_dict(_request_json("GET", _user_path(user_ref)), "사용자 조회")
    except MemoryApiError as exc:
        if exc.status_code == 404:
            return {}
        raise


def _require_user_id(user_id: str | None) -> str:
    """요청 전에 실제 사용자 ID를 검증해 반환한다."""

    found = _find_user_document(user_id)
    if not found:
        raise RuntimeError(
            "사용자를 찾지 못했습니다. "
            "MINDMATE_USER_ID와 MINDMATE_API_KEY가 현재 서버의 사용자 정보와 맞는지 확인하세요."
        )

    resolved_user_id = str(found.get("user_id", "")).strip()
    if not resolved_user_id:
        raise RuntimeError("사용자 프로필 응답에 user_id가 없습니다.")
    return resolved_user_id


def create_session(
    user_id: str | None,
    turns: list[dict[str, Any]],
    session_date: str | None = None,
) -> dict[str, Any]:
    """대화 turn 목록을 원본 세션으로 저장한다."""

    resolved_user_id = _require_user_id(user_id)
    normalized_turns = [
        _normalize_turn(str(turn.get("role", "user")), str(turn.get("text", "")))
        for turn in turns
        if str(turn.get("text", "")).strip()
    ]
    if not normalized_turns:
        raise ValueError("저장할 세션 발화가 없습니다.")

    payload = {
        "session_date": _resolve_date_text(session_date),
        "turns": normalized_turns,
    }
    return _require_dict(
        _request_json("POST", _user_path(resolved_user_id, "/sessions"), payload=payload),
        "세션 저장",
    )


def create_session_from_transcript(
    user_id: str | None,
    transcript: str,
    session_date: str | None = None,
) -> dict[str, Any]:
    """세션 원문 문자열을 turn 목록으로 바꿔 저장한다."""

    turns = _parse_transcript_turns(transcript)
    if not turns:
        raise ValueError("저장할 세션 원문이 비어 있습니다.")
    return create_session(user_id=user_id, turns=turns, session_date=session_date)


def extract_session(user_id: str | None, session_id: str) -> dict[str, Any]:
    """저장된 원본 세션에서 장기 기억 후보를 추출하도록 요청한다."""

    normalized_session_id = str(session_id or "").strip()
    if not normalized_session_id:
        raise ValueError("session_id가 비어 있습니다.")

    resolved_user_id = _require_user_id(user_id)
    return _require_dict(
        _request_json(
            "POST",
            _user_path(resolved_user_id, f"/sessions/{quote(normalized_session_id, safe='')}/extract"),
        ),
        "세션 추출",
    )


def save_transcript_and_extract(
    user_id: str | None,
    transcript: str,
    session_date: str | None = None,
) -> dict[str, Any]:
    """세션 원문을 저장한 뒤 곧바로 장기 기억 추출을 요청한다."""

    session = create_session_from_transcript(
        user_id=user_id,
        transcript=transcript,
        session_date=session_date,
    )
    extraction = extract_session(user_id=user_id, session_id=str(session["session_id"]))
    return {"session": session, "extraction": extraction}


def list_memory_facts(
    user_id: str | None,
    include_expired: bool = False,
    limit: int = 20,
    memory_type: str | None = None,
) -> list[dict[str, Any]]:
    """저장된 장기 기억 사실을 조회한다."""

    resolved_user_id = _require_user_id(user_id)
    facts = _require_list(
        _request_json(
            "GET",
            _user_path(resolved_user_id, "/facts"),
            query={"include_expired": str(bool(include_expired)).lower()},
        ),
        "기억 목록",
    )
    normalized_type = (memory_type or "").strip().lower()
    if normalized_type:
        facts = [
            fact
            for fact in facts
            if str(fact.get("memory_type", "")).strip().lower() == normalized_type
        ]
    return facts[: max(1, limit)]


def search_memory_facts(
    user_id: str | None,
    query_text: str,
    k: int = 5,
    ranking: str = "weighted",
    pool: int = 20,
) -> list[dict[str, Any]]:
    """질문과 관련 높은 장기 기억 사실을 검색한다."""

    normalized_query = str(query_text or "").strip()
    if not normalized_query:
        raise ValueError("검색어가 비어 있습니다.")

    normalized_ranking = (ranking or "weighted").strip().lower()
    if normalized_ranking not in {"weighted", "relevance"}:
        normalized_ranking = "weighted"

    resolved_user_id = _require_user_id(user_id)
    return _require_list(
        _request_json(
            "GET",
            _user_path(resolved_user_id, "/facts/search"),
            query={
                "q": normalized_query,
                "k": max(1, k),
                "ranking": normalized_ranking,
                "pool": max(1, pool),
            },
        ),
        "기억 검색",
    )


def create_memory_note(
    user_id: str | None,
    text: str,
    note_date: str | None = None,
) -> dict[str, Any]:
    """사용자가 직접 남긴 메모를 세션으로 저장하고 기억 추출까지 요청한다."""

    normalized_text = str(text or "").strip()
    if not normalized_text:
        raise ValueError("저장할 메모가 비어 있습니다.")
    transcript = f"USER: {normalized_text}"
    return save_transcript_and_extract(user_id=user_id, transcript=transcript, session_date=note_date)


def list_future_tasks(
    user_id: str | None, *, task_date: str | None = None,
    ready_only: bool = False, limit: int = 100,
) -> list[dict[str, Any]]:
    """JHJ future_tasks 조회. ready_only는 현재 도래가 아니라 시각 확정 여부다."""
    if task_date is not None:
        task_date = date.fromisoformat(task_date).isoformat()
    if type(ready_only) is not bool or type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('Task 조회 옵션이 올바르지 않습니다.')
    resolved_user_id = _require_user_id(user_id)
    return _require_list(_request_json('GET', _user_path(resolved_user_id, '/future-tasks'),
        query={'task_date': task_date, 'ready_only': str(ready_only).lower(), 'limit': limit}), '미래 일정 목록')
