"""모델이 요청한 function call을 로컬 Python 함수로 실행하는 핸들러."""

from __future__ import annotations

import json
import threading
from typing import Any

if __package__ and "." in __package__:
    from .. import local_tools
    from ..event_router import on
    from ..state import send_event, session_state
else:
    import local_tools
    from event_router import on
    from state import send_event, session_state


@on("response.done")
def handle_function_calls(event: dict) -> None:
    """응답이 끝났을 때 function_call 항목이 있으면 백그라운드에서 처리한다."""
    response = event.get("response", {})
    outputs: list[dict[str, Any]] = response.get("output", [])
    function_calls = [item for item in outputs if item.get("type") == "function_call"]
    if not function_calls:
        return

    # 로컬 도구 실행은 네트워크 응답보다 오래 걸릴 수 있다.
    # WebSocket 콜백 스레드를 막지 않도록 별도 worker thread에서 처리한다.
    threading.Thread(
        target=_process_function_calls,
        args=(function_calls,),
        daemon=True,
        name="FunctionCallWorker",
    ).start()


def _process_function_calls(function_calls: list[dict[str, Any]]) -> None:
    """여러 function call을 순서대로 실행하고 필요한 후속 동작을 결정한다."""
    should_create_followup_response = True

    for fc in function_calls:
        result = _process_single_function_call(fc)
        if result.get("action") == "switch_agent_mode":
            should_create_followup_response = False
            break

    if should_create_followup_response:
        # 일반 도구 호출은 결과를 모두 보낸 뒤 모델이 최종 자연어 응답을
        # 만들 수 있게 response.create를 이어서 보낸다.
        send_event({"type": "response.create"})
        session_state.reset_response()
        session_state.is_responding = True
        return

    # 모드 전환 도구가 호출된 경우에는 이전 캐릭터 세션에서 답변을 이어 만들지 않는다.
    # main.py가 요청된 모드로 WebSocket을 다시 연결한 뒤 같은 사용자 입력을 새 세션에 재전송한다.
    session_state.reset_response()


def _process_single_function_call(fc: dict[str, Any]) -> dict[str, Any]:
    """function_call 하나를 파싱하고 실행한 뒤 결과를 다시 서버로 보낸다."""
    tool_name = str(fc.get("name", ""))
    call_id = str(fc.get("call_id", ""))
    raw_arguments = fc.get("arguments", "{}")

    try:
        arguments: dict[str, Any] = json.loads(raw_arguments)
    except json.JSONDecodeError as exc:
        print(f"[도구 호출] 인자를 해석하지 못했습니다: {exc}")
        arguments = {}

    result = local_tools.execute(tool_name, arguments)
    if result.get("action") == "end_session":
        # 모델이 "대화를 끝내겠다"는 의도를 도구 호출로 알려준 경우다.
        # 실제 종료는 WebSocket 콜백 스레드가 아니라 main.py 입력 루프에서 처리한다.
        session_state.end_session_requested = True
    elif result.get("action") == "switch_agent_mode":
        # 모델이 현재 캐릭터보다 다른 캐릭터가 적합하다고 판단한 경우다.
        # 여기서는 요청만 기록하고, 실제 재연결은 main.py 입력 루프에서 처리한다.
        requested_mode = str(result.get("mode") or "").strip()
        if requested_mode == session_state.current_agent_mode:
            result = {
                **result,
                "action": "switch_agent_mode_skipped",
                "message": "이미 현재 모드입니다. 현재 세션에서 바로 답변하세요.",
            }
        else:
            session_state.agent_mode_switch_requested = True
            session_state.requested_agent_mode = requested_mode
            session_state.requested_agent_score = float(result.get("score") or 0.0)
            session_state.requested_agent_reason = str(result.get("reason") or "").strip()

    send_event(
        {
            "type": "conversation.item.create",
            "item": {
                "type": "function_call_output",
                "call_id": call_id,
                "output": json.dumps(result, ensure_ascii=False),
            },
        }
    )
    return result
