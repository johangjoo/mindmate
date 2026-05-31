"""session.created / session.updated 이벤트를 처리하는 핸들러."""

from __future__ import annotations

if __package__ and "." in __package__:
    from ..event_router import on
    from ..state import session_state
else:
    from event_router import on
    from state import session_state


@on("session.created")
def handle_session_created(event: dict) -> None:
    """세션이 처음 생성되면 기본 연결 상태를 초기화한다."""
    session = event.get("session", {})
    session_state.session_id = session.get("id", "unknown")
    session_state.is_connected = True
    session_state.is_session_configured = False
    session_state.session_ready_event.clear()
    print(f"[SESSION] Connected: {session_state.session_id}")
    print(f"[SESSION] Model: {session.get('model', 'unknown')}")


@on("session.updated")
def handle_session_updated(event: dict) -> None:
    """세션 설정이 서버에 반영되면 준비 완료 상태로 바꾼다."""
    session = event.get("session", {})
    tools = session.get("tools", [])
    modalities = session.get("modalities", session.get("output_modalities", []))
    turn_detection = session.get("turn_detection")
    if turn_detection is None:
        turn_detection = session.get("audio", {}).get("input", {}).get("turn_detection")

    session_state.is_session_configured = True
    session_state.session_ready_event.set()

    print(f"[SESSION] Updated modalities: {modalities}")
    print(f"[SESSION] Registered tools: {len(tools)}")
    if turn_detection:
        print(f"[SESSION] VAD: {turn_detection.get('type', 'unknown')}")
    else:
        print("[SESSION] VAD: disabled")


@on("error")
def handle_realtime_error(event: dict) -> None:
    """Realtime 서버가 보낸 오류 이벤트를 사람이 읽기 좋게 출력한다.

    이 핸들러가 없으면 라우터가 단순히 `[unhandled] error`만 출력해서
    어떤 설정이 잘못됐는지 바로 알기 어렵다.
    """

    error = event.get("error", {})
    error_type = error.get("type") or event.get("type", "error")
    code = error.get("code", "")
    message = error.get("message", "")
    event_id = error.get("event_id", "")
    print(
        "[SESSION] Realtime 오류: "
        f"type={error_type}, code={code}, event_id={event_id}, message={message}"
    )
