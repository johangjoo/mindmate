"""모델이 요청한 로컬 function call을 실제 파이썬 함수로 실행한다."""

from __future__ import annotations

import json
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
    """응답 안에 function_call 항목이 있으면 차례대로 실행한다."""
    response = event.get("response", {})
    outputs: list[dict[str, Any]] = response.get("output", [])
    function_calls = [item for item in outputs if item.get("type") == "function_call"]
    if not function_calls:
        return

    print(f"[FUNC_CALL] Processing {len(function_calls)} function call(s)")
    for fc in function_calls:
        _process_single_function_call(fc)

    # 함수 실행 결과를 모델이 다시 읽고 최종 답변을 만들도록 한 번 더 응답 생성을 요청한다.
    send_event({"type": "response.create"})
    session_state.reset_response()
    session_state.is_responding = True


def _process_single_function_call(fc: dict[str, Any]) -> None:
    """function_call 하나를 파싱해서 실행하고 결과를 서버로 돌려준다."""
    tool_name = str(fc.get("name", ""))
    call_id = str(fc.get("call_id", ""))
    raw_arguments = fc.get("arguments", "{}")

    try:
        arguments: dict[str, Any] = json.loads(raw_arguments)
    except json.JSONDecodeError as exc:
        print(f"[FUNC_CALL] Failed to parse arguments: {exc}")
        arguments = {}

    result = local_tools.execute(tool_name, arguments)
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
