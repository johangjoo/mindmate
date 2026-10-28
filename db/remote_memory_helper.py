"""원격 메모리 API와 통신하는 HTTP 헬퍼.

이 모듈은 앱 내부 코드가 서버의 세부 URL을 직접 알지 않아도 되도록
사용자 프로필, 원본 세션, 추출된 기억, 메모리 블록 조회 기능을 한곳에 모은다.

중요한 원칙
1. 서버에 실제로 존재하는 엔드포인트만 호출한다.
2. 보호된 사용자 API에는 항상 `X-API-Key` 헤더를 붙인다.
3. 응답 구조를 앱에서 쓰기 쉬운 딕셔너리와 리스트로 검증해 돌려준다.
4. 예전 함수명은 호환용으로만 유지하고, 내부에서는 최신 세션/기억 API를 사용한다.
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

if __package__ and "." in __package__:
    from ..config import (
        AUTO_CREATE_USER_PROFILE,
        DEFAULT_USER_ID,
        MEMORY_API_BASE_URL,
        MEMORY_API_KEY,
        MEMORY_API_TIMEOUT_SECONDS,
    )
else:
    from config import (
        AUTO_CREATE_USER_PROFILE,
        DEFAULT_USER_ID,
        MEMORY_API_BASE_URL,
        MEMORY_API_KEY,
        MEMORY_API_TIMEOUT_SECONDS,
    )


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
        with urlopen(request, timeout=MEMORY_API_TIMEOUT_SECONDS) as response:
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
    """새 사용자 프로필을 생성한다.

    생성 응답에 포함된 `user_id`와 `api_key`는 다시 볼 수 없는 비밀값이다.
    실수로 사용자를 반복 생성하지 않도록 기본 설정에서는 이 기능을 막아 둔다.
    """

    if not AUTO_CREATE_USER_PROFILE:
        raise RuntimeError(
            "자동 사용자 생성이 꺼져 있습니다. "
            "이미 발급된 user_id와 api_key를 .env에 설정해 주세요."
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
    return _require_dict(_request_json("POST", "/users", payload=payload), "사용자 생성")


def list_user_profiles() -> list[dict[str, Any]]:
    """현재 설정된 사용자 프로필만 목록 형태로 반환한다."""

    return [get_user_profile(None)]


def get_user_profile(user_id: str | None) -> dict[str, Any]:
    """현재 사용자 프로필을 조회한다."""

    resolved_user_id = _require_user_id(user_id)
    return _require_dict(_request_json("GET", _user_path(resolved_user_id)), "사용자 조회")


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


def create_session_from_text(
    user_id: str | None,
    text: str,
    session_date: str | None = None,
    role: str = "user",
) -> dict[str, Any]:
    """짧은 텍스트 한 덩어리를 단일 turn 세션으로 저장한다."""

    return create_session(
        user_id=user_id,
        turns=[_normalize_turn(role, text)],
        session_date=session_date,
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


def list_sessions(user_id: str | None, limit: int = 10) -> list[dict[str, Any]]:
    """최근 원본 세션 목록을 조회한다."""

    resolved_user_id = _require_user_id(user_id)
    sessions = _require_list(
        _request_json("GET", _user_path(resolved_user_id, "/sessions")),
        "세션 목록",
    )
    return sessions[: max(1, limit)]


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


def get_memory_block(
    user_id: str | None,
    k_reflections: int = 5,
    m_facts: int = 12,
    recent_split: float = 0.5,
) -> dict[str, Any]:
    """세션 지시문에 넣기 좋은 메모리 블록을 조회한다."""

    resolved_user_id = _require_user_id(user_id)
    return _require_dict(
        _request_json(
            "GET",
            _user_path(resolved_user_id, "/memory-block"),
            query={
                "k_reflections": max(0, k_reflections),
                "m_facts": max(0, m_facts),
                "recent_split": min(1.0, max(0.0, recent_split)),
            },
        ),
        "메모리 블록",
    )


def create_reflections(
    user_id: str | None,
    limit: int = 20,
    max_reflections: int = 3,
    since: str | None = None,
) -> list[dict[str, Any]]:
    """누적된 기억 사실에서 상위 통찰 생성을 요청한다."""

    resolved_user_id = _require_user_id(user_id)
    result = _request_json(
        "POST",
        _user_path(resolved_user_id, "/reflect"),
        payload={
            "limit": max(2, limit),
            "max_reflections": max(1, max_reflections),
            "since": _resolve_date_text(since) if since else None,
        },
    )
    return _require_list(result, "통찰 생성")


def list_reflections(user_id: str | None, limit: int = 10) -> list[dict[str, Any]]:
    """저장된 상위 통찰 목록을 조회한다."""

    resolved_user_id = _require_user_id(user_id)
    reflections = _require_list(
        _request_json("GET", _user_path(resolved_user_id, "/reflections")),
        "통찰 목록",
    )
    return reflections[: max(1, limit)]


def search_reflections(
    user_id: str | None,
    query_text: str,
    k: int = 5,
) -> list[dict[str, Any]]:
    """질문과 관련 높은 상위 통찰을 검색한다."""

    normalized_query = str(query_text or "").strip()
    if not normalized_query:
        raise ValueError("검색어가 비어 있습니다.")

    resolved_user_id = _require_user_id(user_id)
    return _require_list(
        _request_json(
            "GET",
            _user_path(resolved_user_id, "/reflections/search"),
            query={"q": normalized_query, "k": max(1, k)},
        ),
        "통찰 검색",
    )


def ingest_text(
    user_id: str | None,
    raw_text: str,
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """호환용 함수: 발화 한 건을 단일 turn 세션으로 저장한다."""

    return create_session_from_text(
        user_id=user_id,
        text=raw_text,
        session_date=interaction_date,
        role="user",
    )


def list_interactions(
    user_id: str | None,
    limit: int = 5,
    interaction_date: str | None = None,
) -> list[dict[str, Any]]:
    """호환용 함수: 원본 세션 목록을 예전 대화 기록 형태로 변환한다."""

    sessions = list_sessions(user_id=user_id, limit=limit)
    if interaction_date:
        target_date = _resolve_date_text(interaction_date)
        sessions = [
            session for session in sessions if str(session.get("session_date", "")) == target_date
        ]

    items: list[dict[str, Any]] = []
    for session in sessions:
        items.append(
            {
                "session_id": session.get("session_id"),
                "interaction_date": session.get("session_date"),
                "conversation_text": session.get("raw_text", ""),
                "raw_text": session.get("raw_text", ""),
                "transcript": session.get("transcript", []),
            }
        )
    return items


def create_diary(
    user_id: str | None,
    diary_text: str,
    diary_date: str | None = None,
) -> dict[str, Any]:
    """호환용 함수: 사용자가 남긴 활동 메모를 기억으로 저장한다."""

    return create_memory_note(user_id=user_id, text=diary_text, note_date=diary_date)


def list_diaries(
    user_id: str | None,
    limit: int = 10,
    diary_date: str | None = None,
) -> list[dict[str, Any]]:
    """호환용 함수: 활동 관련 기억 사실을 예전 요약 기록 형태로 변환한다."""

    facts = list_memory_facts(user_id=user_id, limit=limit * 3)
    if diary_date:
        target_date = _resolve_date_text(diary_date)
        facts = [
            fact
            for fact in facts
            if str(fact.get("event_time") or fact.get("created_at", ""))[:10] == target_date
        ]

    items: list[dict[str, Any]] = []
    for fact in facts[: max(1, limit)]:
        items.append(
            {
                "memory_id": fact.get("memory_id"),
                "diary_date": fact.get("event_time") or str(fact.get("created_at", ""))[:10],
                "diary_text": fact.get("content", ""),
                "memory_type": fact.get("memory_type"),
                "importance": fact.get("importance"),
            }
        )
    return items


def create_task(
    user_id: str | None,
    task_text: str,
    task_date: str | None = None,
) -> dict[str, Any]:
    """호환용 함수: 할 일 메모를 저장하고 기억 추출을 요청한다."""

    text = f"할 일: {task_text.strip()}"
    return create_memory_note(user_id=user_id, text=text, note_date=task_date)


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


def list_tasks(
    user_id: str | None,
    limit: int = 10,
    task_date: str | None = None,
) -> list[dict[str, Any]]:
    """호환용 함수: task 유형의 기억 사실을 예전 할 일 형태로 변환한다."""

    facts = list_memory_facts(user_id=user_id, limit=limit * 3, memory_type="task")
    if task_date:
        target_date = _resolve_date_text(task_date)
        facts = [
            fact
            for fact in facts
            if str(fact.get("event_time") or fact.get("created_at", ""))[:10] == target_date
        ]

    items: list[dict[str, Any]] = []
    for fact in facts[: max(1, limit)]:
        items.append(
            {
                "memory_id": fact.get("memory_id"),
                "task_date": fact.get("event_time") or str(fact.get("created_at", ""))[:10],
                "task_text": fact.get("content", ""),
                "importance": fact.get("importance"),
            }
        )
    return items


def get_user_context(
    user_id: str | None,
    interaction_limit: int = 3,
    diary_limit: int = 10,
    task_limit: int = 10,
    emotion_limit: int = 10,
) -> dict[str, Any]:
    """호환용 함수: 프로필과 최신 메모리 블록을 함께 반환한다."""

    user = get_user_profile(user_id)
    memory_block = get_memory_block(
        user_id=user_id,
        k_reflections=min(5, max(0, emotion_limit)),
        m_facts=max(1, diary_limit + task_limit),
    )
    return {
        "user": user,
        "memory_block": memory_block,
        "recent_interactions": list_interactions(user_id, limit=interaction_limit),
        "recent_diaries": list_diaries(user_id, limit=diary_limit),
        "recent_tasks": list_tasks(user_id, limit=task_limit),
    }


def request_organize_now(
    user_id: str | None,
    transcript: str,
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """호환용 함수: 세션 원문을 저장하고 장기 기억 추출을 요청한다."""

    normalized_transcript = str(transcript or "").strip()
    if not normalized_transcript:
        return {"accepted": False, "message": "저장할 세션 원문이 비어 있습니다."}

    result = save_transcript_and_extract(
        user_id=user_id,
        transcript=normalized_transcript,
        session_date=interaction_date,
    )
    return {
        "accepted": True,
        "message": "세션 저장과 기억 추출 요청을 완료했습니다.",
        **result,
    }


def create_emotion_analysis(
    user_id: str | None,
    period_type: str,
    period_key: str,
    summary: str,
    emotion_overview: str,
    actions: str | None = None,
) -> dict[str, Any]:
    """호환용 함수: 별도 감정 분석 저장 API가 없음을 명확히 알린다."""

    raise RuntimeError("현재 메모리 API는 별도 감정 분석 저장 엔드포인트를 제공하지 않습니다.")


def list_emotion_analyses(
    user_id: str | None,
    limit: int = 20,
    period_type: str | None = None,
    period_key: str | None = None,
) -> list[dict[str, Any]]:
    """호환용 함수: 별도 감정 분석 목록이 없으므로 빈 목록을 반환한다."""

    return []
