"""사용자 발화와 세션 원문을 메모리 저장소에 자동 저장하는 보조 모듈."""

from __future__ import annotations

import threading
from datetime import date
from typing import Any

if __package__:
    from .config import (
        AUTO_ORGANIZE_SESSION_ON_EXIT,
        AUTO_SAVE_USER_UTTERANCES,
        DEFAULT_USER_ID,
    )
    from .db import remote_memory_helper
else:
    from config import (
        AUTO_ORGANIZE_SESSION_ON_EXIT,
        AUTO_SAVE_USER_UTTERANCES,
        DEFAULT_USER_ID,
    )
    from db import remote_memory_helper


def _resolve_user_id(user_id: str | None) -> str:
    """비어 있는 사용자 ID는 현재 설정된 사용자 ID로 채운다."""

    value = (user_id or "").strip()
    return value or DEFAULT_USER_ID


def _resolve_interaction_date(interaction_date: str | None) -> str:
    """날짜가 비어 있으면 오늘 날짜를 사용한다."""

    value = (interaction_date or "").strip()
    return value or date.today().isoformat()


def _ensure_user_profile(user_id: str) -> None:
    """자동 저장 전에 현재 사용자 프로필이 존재하는지 확인한다.

    자동 저장 중에 새 사용자를 만들면 환경 변수 오류를 늦게 발견하게 된다.
    그래서 저장 전에는 현재 설정된 사용자만 조회하고, 조회가 실패하면 저장을 멈춘다.
    이 방식이 민감한 사용자 데이터가 엉뚱한 프로필에 쌓이는 일을 막아 준다.
    """

    remote_memory_helper.get_user_profile(user_id)


def persist_user_utterance_now(
    text: str,
    *,
    user_id: str | None = None,
    interaction_date: str | None = None,
    source: str = "unknown",
) -> dict[str, Any]:
    """사용자 발화 한 건을 단일 turn 세션으로 즉시 저장한다.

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
        save_result = remote_memory_helper.create_session_from_text(
            user_id=resolved_user_id,
            text=normalized_text,
            session_date=resolved_date,
            role="user",
        )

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


def request_session_organize_now(
    transcript: str,
    *,
    user_id: str | None = None,
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """세션 종료 후 전체 원문을 저장하고 장기 기억 추출을 요청한다.

    콘솔 앱 종료 흐름이 저장 실패 때문에 멈추면 사용자 경험이 나빠진다.
    그래서 설정이 비어 있거나 서버가 거절해도 예외를 밖으로 던지지 않고,
    실패 내용을 딕셔너리로 정리해 호출자에게 돌려준다.
    """

    normalized_transcript = str(transcript or "").strip()
    if not normalized_transcript:
        return {"ok": False, "skipped": True, "reason": "empty_transcript"}
    if not AUTO_ORGANIZE_SESSION_ON_EXIT:
        return {"ok": False, "skipped": True, "reason": "disabled"}

    resolved_user_id = _resolve_user_id(user_id)
    try:
        result = remote_memory_helper.save_transcript_and_extract(
            user_id=resolved_user_id,
            transcript=normalized_transcript,
            session_date=interaction_date,
        )
        print("[ORGANIZE] 세션 저장과 기억 추출 요청을 완료했습니다.")
        return {"ok": True, "result": result}
    except Exception as exc:
        print(f"[ORGANIZE] 세션 저장 요청을 건너뜁니다: {exc}")
        return {
            "ok": False,
            "user_id": resolved_user_id,
            "message": str(exc),
        }
