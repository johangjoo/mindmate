"""사용자 발화를 메모리 저장소에 자동 저장하는 보조 모듈."""

from __future__ import annotations

import threading
from datetime import date
from typing import Any

if __package__:
    from . import local_tools
    from .config import AUTO_SAVE_USER_UTTERANCES, DEFAULT_USER_ID
else:
    import local_tools
    from config import AUTO_SAVE_USER_UTTERANCES, DEFAULT_USER_ID


def _resolve_user_id(user_id: str | None) -> str:
    """비어 있는 사용자 ID는 기본 사용자 ID로 채운다."""
    value = (user_id or "").strip()
    return value or DEFAULT_USER_ID


def _resolve_interaction_date(interaction_date: str | None) -> str:
    """날짜가 비어 있으면 오늘 날짜를 사용한다."""
    value = (interaction_date or "").strip()
    return value or date.today().isoformat()


def _ensure_user_profile(user_id: str) -> None:
    """자동 저장 전에 서버에 사용자가 있는지만 확인한다.

    예전 코드는 사용자가 없으면 `create_user_profile`을 호출해 새 사용자를 만들었다.
    하지만 현재 JHJ 서버에는 이미 `johangjoo` 사용자가 있고,
    테스트 중 새 사용자를 만들면 user 테이블이 계속 늘어난다.

    그래서 지금은 자동 생성하지 않는다.
    사용자를 찾지 못하면 `MINDMATE_USER_ID` 또는 `MINDMATE_API_KEY` 설정이 잘못된 것으로 보고
    저장을 중단한다.
    """
    profile_result = local_tools.get_user_profile(user_id=user_id)
    if profile_result.get("ok") and profile_result.get("user"):
        return

    message = profile_result.get(
        "message",
        "사용자 프로필을 찾지 못했습니다.",
    )
    raise RuntimeError(
        f"{message} 자동 사용자 생성은 꺼져 있습니다. "
        "기본값은 MINDMATE_USER_ID=johangjoo 입니다."
    )


def persist_user_utterance_now(
    text: str,
    *,
    user_id: str | None = None,
    interaction_date: str | None = None,
    source: str = "unknown",
) -> dict[str, Any]:
    """사용자 발화 한 건을 즉시 저장한다.

    이 함수는 실제 저장 작업을 수행하는 동기 함수다.
    이벤트 핸들러처럼 응답 속도가 중요한 곳에서는
    `schedule_user_utterance_save()`를 통해 백그라운드 스레드로 실행하는 편이 안전하다.
    """
    normalized_text = str(text or "").strip()
    if not normalized_text:
        return {"ok": False, "skipped": True, "reason": "empty_text"}

    if not AUTO_SAVE_USER_UTTERANCES:
        return {"ok": False, "skipped": True, "reason": "disabled"}

    resolved_user_id = _resolve_user_id(user_id)
    resolved_date = _resolve_interaction_date(interaction_date)

    try:
        _ensure_user_profile(resolved_user_id)
        save_result = local_tools.ingest_text(
            user_id=resolved_user_id,
            raw_text=normalized_text,
            interaction_date=resolved_date,
        )
        if not save_result.get("ok"):
            raise RuntimeError(save_result.get("message", "failed to ingest text"))

        print(
            f"[AUTO_SAVE] Stored user utterance from {source} "
            f"(user={resolved_user_id}, date={resolved_date})"
        )
        return {
            "ok": True,
            "user_id": resolved_user_id,
            "interaction_date": resolved_date,
            "result": save_result,
        }
    except Exception as exc:
        print(f"[AUTO_SAVE] Failed to store user utterance from {source}: {exc}")
        return {
            "ok": False,
            "user_id": resolved_user_id,
            "interaction_date": resolved_date,
            "message": str(exc),
        }


def schedule_user_utterance_save(
    text: str,
    *,
    user_id: str | None = None,
    interaction_date: str | None = None,
    source: str = "unknown",
) -> threading.Thread | None:
    """사용자 발화 저장 작업을 백그라운드 스레드로 예약한다."""
    if not AUTO_SAVE_USER_UTTERANCES:
        return None

    normalized_text = str(text or "").strip()
    if not normalized_text:
        return None

    worker = threading.Thread(
        target=persist_user_utterance_now,
        kwargs={
            "text": normalized_text,
            "user_id": user_id,
            "interaction_date": interaction_date,
            "source": source,
        },
        daemon=True,
        name="AutoSaveUserUtterance",
    )
    worker.start()
    return worker
