"""프로필, 장기 기억, 일정, 날씨 처리를 위한 로컬 도구 모음.

이 파일은 도구 이름과 함수를 연결하고 실행 결과를 반환한다.
입력 스키마는 tool_definitions, 날씨 처리는 weather에 모아 둔다.
메모리·캘린더 함수와 기존 공개 이름은 여기에서 계속 제공한다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

if __package__:
    from .agent_mode_router import normalize_agent_mode
    from .tool_definitions import TOOL_DEFINITIONS
    from .weather import get_daily_weather, get_weather
else:
    from agent_mode_router import normalize_agent_mode
    from tool_definitions import TOOL_DEFINITIONS
    from weather import get_daily_weather, get_weather

# 도구 이름과 실제 파이썬 함수를 연결해 두는 간단한 등록표다.
_registry: dict[str, Callable[..., Any]] = {}


def register(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """도구 이름으로 함수를 등록하는 데코레이터.

    Realtime 모델이 function call을 만들면
    이 등록표를 기준으로 어떤 파이썬 함수를 실행할지 찾게 된다.
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        _registry[name] = fn
        return fn

    return decorator


def _db() -> tuple[Any, str]:
    """현재 설정에 맞는 DB 헬퍼와 사용자 ID를 안전하게 불러온다.

    패키지로 실행할 때와 단일 파일처럼 실행할 때 import 경로가 달라질 수 있어서
    두 경우를 모두 처리한다.
    """
    try:
        from .config import DEFAULT_USER_ID
        from .db import remote_memory_helper as db_helper
    except ImportError:
        from config import DEFAULT_USER_ID
        from db import remote_memory_helper as db_helper
    return db_helper, DEFAULT_USER_ID


def _resolve_user_id(user_id: str | None, default_user_id: str) -> str:
    """비어 있는 사용자 ID를 현재 설정된 사용자 ID로 치환한다."""
    value = (user_id or "").strip()
    return value or default_user_id


@register("create_user_profile")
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
    """원격 메모리 API의 `POST /users` 스키마에 맞춰 새 사용자를 만든다.

    기본 설정에서는 helper가 자동 생성을 막는다.
    이 tool은 서버 관리자가 의도적으로 새 사용자를 만들 때만 사용할 수 있다.
    """
    try:
        db_helper, _ = _db()
        user = db_helper.create_user_profile(
            user_name=user_name,
            age=age,
            birth_date=birth_date,
            persona=persona,
            robot_name=robot_name,
            job=job,
            living_info=living_info,
            location=location,
            habit=habit,
        )
        return {"ok": True, "user": user}
    except Exception as exc:
        print(f"[도구] create_user_profile error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_user_profiles")
def list_user_profiles() -> dict[str, Any]:
    """현재 설정된 사용자만 반환한다.

    이 함수는 예전 코드 호환을 위해 남겨 둔다.
    다만 전체 사용자 목록을 모델이나 클라이언트에 보여주지 않도록
    DB helper에서 현재 .env에 연결된 사용자 프로필 1건만 가져오게 했다.
    """
    try:
        db_helper, _ = _db()
        users = db_helper.list_user_profiles()
        return {"ok": True, "count": len(users), "users": users}
    except Exception as exc:
        print(f"[도구] list_user_profiles error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_user_profile")
def get_user_profile(user_id: str | None = None) -> dict[str, Any]:
    """현재 설정된 사용자 프로필을 조회한다.

    `user_id`를 비워 두면 `.env`의 `MINDMATE_USER_ID`를 사용한다.
    다른 사용자의 user_id를 넣으면 서버의 API key 검사가 거절할 수 있다.
    """
    try:
        db_helper, _ = _db()
        user = db_helper.get_user_profile(user_id)
        return {"ok": bool(user), "user": user}
    except Exception as exc:
        print(f"[도구] get_user_profile error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("search_memory_facts")
def search_memory_facts(
    user_id: str | None = None,
    query_text: str = "",
    k: int = 5,
    ranking: str = "weighted",
) -> dict[str, Any]:
    """질문과 관련 높은 장기 기억을 검색한다.

    사용자가 과거 정보, 취향, 반복 습관, 할 일, 관계 맥락을 물을 때
    가장 먼저 사용할 수 있는 가벼운 검색 도구다.
    """
    try:
        db_helper, _ = _db()
        facts = db_helper.search_memory_facts(
            user_id=user_id,
            query_text=query_text,
            k=k,
            ranking=ranking,
        )
        return {"ok": True, "count": len(facts), "facts": facts}
    except Exception as exc:
        print(f"[도구] search_memory_facts error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_memory_facts")
def list_memory_facts(
    user_id: str | None = None,
    limit: int = 10,
    memory_type: str | None = None,
) -> dict[str, Any]:
    """저장된 장기 기억 목록을 조회한다.

    검색어가 애매하거나 최근 저장된 내용을 전체적으로 훑어야 할 때만 사용한다.
    """
    try:
        db_helper, _ = _db()
        facts = db_helper.list_memory_facts(
            user_id=user_id,
            limit=limit,
            memory_type=memory_type,
        )
        return {"ok": True, "count": len(facts), "facts": facts}
    except Exception as exc:
        print(f"[도구] list_memory_facts error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_memory_block")
def get_memory_block(
    user_id: str | None = None,
    k_reflections: int = 5,
    m_facts: int = 12,
) -> dict[str, Any]:
    """세션 지시문에 넣기 좋은 메모리 블록을 조회한다.

    여러 종류의 맥락이 함께 필요할 때 쓰는 종합 조회 도구다.
    단순한 과거 정보 질문에는 `search_memory_facts`가 더 가볍다.
    """
    try:
        db_helper, _ = _db()
        memory_block = db_helper.get_memory_block(
            user_id=user_id,
            k_reflections=k_reflections,
            m_facts=m_facts,
        )
        return {"ok": True, "memory_block": memory_block}
    except Exception as exc:
        print(f"[도구] get_memory_block error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("create_memory_note")
def create_memory_note(
    user_id: str | None = None,
    text: str = "",
    note_date: str | None = None,
) -> dict[str, Any]:
    """사용자가 명시적으로 저장을 부탁한 메모를 장기 기억 후보로 저장한다."""
    try:
        db_helper, _ = _db()
        result = db_helper.create_memory_note(
            user_id=user_id,
            text=text,
            note_date=note_date,
        )
        return {"ok": True, **result}
    except Exception as exc:
        print(f"[도구] create_memory_note error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("ingest_text")
def ingest_text(
    user_id: str | None = None,
    raw_text: str = "",
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 대화 원문 한 줄을 단일 turn 세션으로 저장한다."""
    try:
        db_helper, _ = _db()
        interaction = db_helper.ingest_text(
            user_id=user_id,
            raw_text=raw_text,
            interaction_date=interaction_date,
        )
        return {"ok": True, "interaction": interaction}
    except Exception as exc:
        print(f"[도구] ingest_text error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_interactions")
def list_interactions(
    user_id: str | None = None,
    limit: int = 5,
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """사용자의 대화 원문을 조회한다.

    대화 원문은 길어서 토큰을 많이 쓸 수 있다.
    그래서 기본 조회 개수는 작게 두고, 사용자가 실제 발화 내용을 물을 때만 사용한다.
    """
    try:
        db_helper, _ = _db()
        interactions = db_helper.list_interactions(
            user_id=user_id,
            limit=limit,
            interaction_date=interaction_date,
        )
        return {"ok": True, "count": len(interactions), "interactions": interactions}
    except Exception as exc:
        print(f"[도구] list_interactions error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("create_diary")
def create_diary(
    user_id: str | None = None,
    diary_text: str = "",
    diary_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 활동 메모를 장기 기억 후보로 저장한다."""
    try:
        db_helper, _ = _db()
        diary = db_helper.create_diary(
            user_id=user_id,
            diary_text=diary_text,
            diary_date=diary_date,
        )
        return {"ok": True, "diary": diary}
    except Exception as exc:
        print(f"[도구] create_diary error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_diaries")
def list_diaries(
    user_id: str | None = None,
    limit: int = 10,
    diary_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 활동 관련 장기 기억을 예전 요약 형태로 조회한다.

    새 도구를 사용할 수 있는 경우에는 `search_memory_facts`를 우선 사용한다.
    """
    try:
        db_helper, _ = _db()
        diaries = db_helper.list_diaries(
            user_id=user_id,
            limit=limit,
            diary_date=diary_date,
        )
        return {"ok": True, "count": len(diaries), "diaries": diaries}
    except Exception as exc:
        print(f"[도구] list_diaries error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("create_task")
def create_task(
    user_id: str | None = None,
    task_text: str = "",
    task_date: str | None = None,
) -> dict[str, Any]:
    """할 일이나 일정성 메모를 장기 기억 후보로 저장한다."""
    try:
        db_helper, _ = _db()
        task = db_helper.create_task(
            user_id=user_id,
            task_text=task_text,
            task_date=task_date,
        )
        return {"ok": True, "task": task}
    except Exception as exc:
        print(f"[도구] create_task error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_tasks")
def list_tasks(
    user_id: str | None = None,
    limit: int = 10,
    task_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: task 유형 장기 기억을 예전 할 일 형태로 조회한다.

    새 도구를 사용할 수 있는 경우에는 `search_memory_facts`나 `list_memory_facts`를 우선 사용한다.
    """
    try:
        db_helper, _ = _db()
        tasks = db_helper.list_tasks(
            user_id=user_id,
            limit=limit,
            task_date=task_date,
        )
        return {"ok": True, "count": len(tasks), "tasks": tasks}
    except Exception as exc:
        print(f"[도구] list_tasks error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_user_context")
def get_user_context(
    user_id: str | None = None,
    interaction_limit: int = 3,
    diary_limit: int = 10,
    task_limit: int = 10,
    emotion_limit: int = 10,
) -> dict[str, Any]:
    """호환용 도구: 프로필과 메모리 블록을 함께 가져온다.

    새 도구를 사용할 수 있는 경우에는 `get_memory_block`을 우선 사용한다.
    """
    try:
        db_helper, _ = _db()
        context = db_helper.get_user_context(
            user_id=user_id,
            interaction_limit=interaction_limit,
            diary_limit=diary_limit,
            task_limit=task_limit,
            emotion_limit=emotion_limit,
        )
        return {"ok": True, "context": context}
    except Exception as exc:
        print(f"[도구] get_user_context error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_emotion_analysis")
def get_emotion_analysis(
    user_id: str | None = None,
    period_type: str = "",
    period_key: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 별도 감정 분석 결과를 조회한다.

    현재 기본 메모리 API는 별도 감정 분석 목록을 제공하지 않으므로,
    조회 결과가 없으면 사용자에게 준비되지 않은 기능이라고 안내한다.
    """
    normalized_period_type = (period_type or "").strip().lower()
    if normalized_period_type not in {"day", "week"}:
        return {
            "ok": False,
            "message": "period_type은 'day' 또는 'week'만 사용할 수 있습니다.",
        }

    try:
        db_helper, _ = _db()
        analyses = db_helper.list_emotion_analyses(
            user_id=user_id,
            limit=1,
            period_type=normalized_period_type,
            period_key=period_key,
        )
        if not analyses:
            return {
                "ok": False,
                "message": "조회 조건에 맞는 감정 분석 결과가 없습니다.",
                "period_type": normalized_period_type,
                "period_key": period_key,
            }
        return {
            "ok": True,
            "emotion_analysis": analyses[0],
        }
    except Exception as exc:
        print(f"[도구] get_emotion_analysis error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("end_session")
def end_session() -> dict[str, Any]:
    """사용자가 대화를 끝내려는 의도를 모델이 감지했을 때 호출한다.

    handler는 이 결과의 `action` 값을 보고 메인 입력 루프를 종료할 수 있다.
    """
    return {
        "ok": True,
        "action": "end_session",
        "message": "사용자가 대화 종료를 요청했습니다.",
    }


def _normalize_switch_score(score: Any) -> float:
    """모델이 넘긴 전환 점수를 0~10 범위의 숫자로 안전하게 정리한다."""
    try:
        numeric_score = float(score)
    except (TypeError, ValueError):
        numeric_score = 0.0
    return max(0.0, min(10.0, numeric_score))


@register("switch_agent_mode")
def switch_agent_mode(
    mode: str,
    score: float | int | str,
    reason: str | None = None,
) -> dict[str, Any]:
    """모델이 판단한 새 캐릭터 모드를 메인 루프에 전달한다.

    이 함수 자체는 WebSocket을 직접 닫지 않는다. 도구 실행은 별도 worker
    thread에서 일어나므로, 실제 재연결은 입력 루프를 관리하는 main.py가 맡는다.
    """
    normalized_mode = normalize_agent_mode(mode)
    normalized_score = _normalize_switch_score(score)
    cleaned_reason = str(reason or "").strip()

    if normalized_score < 7.0:
        return {
            "ok": True,
            "action": "switch_agent_mode_skipped",
            "mode": normalized_mode,
            "score": normalized_score,
            "reason": cleaned_reason,
            "message": "전환 점수가 7점 미만이므로 현재 세션을 유지합니다.",
        }

    return {
        "ok": True,
        "action": "switch_agent_mode",
        "mode": normalized_mode,
        "score": normalized_score,
        "reason": cleaned_reason,
        "message": f"{normalized_mode} 모드로 새 Realtime 세션을 시작해야 합니다.",
    }


@register("create_calendar_event")
def create_calendar_event(
    summary: str,
    start_time: str,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
    calendar_id: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더에 새 일정을 추가한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        event = google_calendar_helper.create_calendar_event(
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description,
            location=location,
            calendar_id=calendar_id,
        )
        return {"ok": True, "event": event}
    except Exception as exc:
        print(f"[도구] create_calendar_event error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_calendar_events")
def list_calendar_events(
    calendar_id: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    query: str | None = None,
    max_results: int = 10,
) -> dict[str, Any]:
    """구글 캘린더 일정을 조회한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        result = google_calendar_helper.list_calendar_events(
            calendar_id=calendar_id,
            start_time=start_time,
            end_time=end_time,
            query=query,
            max_results=max_results,
        )
        return {"ok": True, **result}
    except Exception as exc:
        print(f"[도구] list_calendar_events error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("update_calendar_event")
def update_calendar_event(
    event_id: str,
    calendar_id: str | None = None,
    summary: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더 기존 일정을 수정한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        event = google_calendar_helper.update_calendar_event(
            event_id=event_id,
            calendar_id=calendar_id,
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description,
            location=location,
        )
        return {"ok": True, "event": event}
    except Exception as exc:
        print(f"[도구] update_calendar_event error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("delete_calendar_event")
def delete_calendar_event(
    event_id: str,
    calendar_id: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더 기존 일정을 삭제한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        result = google_calendar_helper.delete_calendar_event(
            event_id=event_id,
            calendar_id=calendar_id,
        )
        return {"ok": True, **result}
    except Exception as exc:
        print(f"[도구] delete_calendar_event error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_current_time")
def get_current_time() -> dict[str, Any]:
    """현재 날짜와 시간을 반환한다."""
    now = datetime.now()
    return {
        "ok": True,
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
        "iso": now.isoformat(),
        "weekday": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][now.weekday()],
    }


# 별도 모듈의 함수를 그대로 등록하여 기존 공개 이름과 실행 경로를 유지한다.
register("get_weather")(get_weather)
register("get_daily_weather")(get_daily_weather)


def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """등록된 도구 이름을 찾아 실제 함수를 실행한다."""
    fn = _registry.get(name)
    if fn is None:
        print(f"[도구] 알 수 없는 도구: {name}")
        return {"ok": False, "message": f"알 수 없는 도구입니다: {name}"}

    try:
        result = fn(**arguments)
        return result
    except Exception as exc:
        print(f"[도구] 도구 실행 오류 ({name}): {exc}")
        return {"ok": False, "message": f"도구 실행에 실패했습니다: {exc}"}
