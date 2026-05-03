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

    print(f"[FUNC_CALL] Processing {len(function_calls)} function call(s)")

    # 로컬 도구 실행은 네트워크 응답보다 느릴 수 있으므로 WebSocket 콜백 스레드를 막지 않게 분리한다.
    threading.Thread(
        target=_process_function_calls,
        args=(function_calls,),
        daemon=True,
        name="FunctionCallWorker",
    ).start()


def _process_function_calls(function_calls: list[dict[str, Any]]) -> None:
    """여러 function call을 순서대로 실행한 뒤 후속 응답 생성을 요청한다."""
    for fc in function_calls:
        _process_single_function_call(fc)

    # function_call_output들을 모두 보낸 뒤 모델이 최종 자연어 응답을 만들 수 있게 response.create를 보낸다.
    send_event({"type": "response.create"})
    session_state.reset_response()
    session_state.is_responding = True


def _process_single_function_call(fc: dict[str, Any]) -> None:
    """function_call 하나를 파싱하고 실행한 뒤 결과를 다시 서버로 보낸다."""
    tool_name = str(fc.get("name", ""))
    call_id = str(fc.get("call_id", ""))
    raw_arguments = fc.get("arguments", "{}")

    try:
        arguments: dict[str, Any] = json.loads(raw_arguments)
    except json.JSONDecodeError as exc:
        print(f"[FUNC_CALL] Failed to parse arguments: {exc}")
        arguments = {}

    result = local_tools.execute(tool_name, arguments)
    if result.get("action") == "end_session":
        # 모델이 "대화를 끝내자"는 의도를 도구 호출로 알려준 경우다.
        # 실제 종료는 WebSocket 콜백 스레드가 아니라 main.py 입력 루프에서 처리한다.
        session_state.end_session_requested = True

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
