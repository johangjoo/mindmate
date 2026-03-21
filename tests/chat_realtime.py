from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from websocket import WebSocket, create_connection


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.tools.emotion_tool import EmotionTool
from app.tools.memory_tool import MemoryTool
from app.tools.registry import ToolRegistry
from app.tools.schedule_tool import ScheduleTool


ENV_PATH = PROJECT_ROOT / ".env"


def load_env(path: Path = ENV_PATH) -> None:
    """프로젝트 루트의 .env 파일을 읽어 환경변수로 반영한다."""

    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ[key.strip()] = value.strip()


class RealtimeChatClient:
    """Realtime API로 텍스트 대화를 테스트하는 최소 클라이언트."""

    def __init__(self) -> None:
        load_env()
        self.api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.model = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime").strip() or "gpt-realtime"
        self.ws: WebSocket | None = None
        self.registry = self._build_registry()

    def run(self) -> None:
        """터미널에서 사용자 입력을 받아 Realtime 대화를 진행한다."""

        if not self.api_key:
            raise RuntimeError(
                f"OPENAI_API_KEY가 없습니다. {ENV_PATH} 파일에 API 키를 넣어주세요."
            )

        self.ws = self._connect()
        self._send_session_update()

        print("Realtime chat connected. 종료하려면 exit 또는 quit 를 입력하세요.")
        while True:
            user_text = input("you > ").strip()
            if not user_text:
                continue
            if user_text.lower() in {"exit", "quit"}:
                break

            self._send_user_message(user_text)
            answer = self._wait_for_assistant_text()
            print(f"assistant > {answer}")

        self.ws.close()

    def _build_registry(self) -> ToolRegistry:
        registry = ToolRegistry()
        registry.register(ScheduleTool())
        registry.register(MemoryTool())
        registry.register(EmotionTool())
        return registry

    def _connect(self) -> WebSocket:
        url = f"wss://api.openai.com/v1/realtime?model={self.model}"
        return create_connection(
            url,
            header=[f"Authorization: Bearer {self.api_key}", "OpenAI-Beta: realtime=v1"],
        )

    def _send_session_update(self) -> None:
        event = {
            "type": "session.update",
            "session": {
                "instructions": (
                    "You are MindMate, a helpful assistant for a capstone project. "
                    "Use tools when the user asks about schedules, memory, or emotion analysis. "
                    "If a tool is useful, call it. After receiving tool output, answer in Korean."
                ),
                "modalities": ["text"],
                "tools": self._tool_definitions(),
                "tool_choice": "auto",
            },
        }
        self._send(event)

    def _tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "name": "schedule",
                "description": "일정을 추가, 조회, 삭제한다.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["add", "list", "delete"]},
                        "schedule_id": {"type": "string"},
                        "title": {"type": "string"},
                        "date": {"type": "string"},
                        "note": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
            {
                "type": "function",
                "name": "memory",
                "description": "사용자 기억을 저장하거나 검색한다.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["save", "search"]},
                        "memory_id": {"type": "string"},
                        "topic": {"type": "string"},
                        "content": {"type": "string"},
                        "keyword": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
            {
                "type": "function",
                "name": "emotion",
                "description": "사용자 발화를 바탕으로 감정과 스트레스 수준을 분석한다.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["analyze"]},
                        "text": {"type": "string"},
                    },
                    "required": ["action", "text"],
                },
            },
        ]

    def _send_user_message(self, text: str) -> None:
        self._send(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                },
            }
        )
        self._send({"type": "response.create"})

    def _wait_for_assistant_text(self) -> str:
        if self.ws is None:
            raise RuntimeError("WebSocket이 연결되지 않았습니다.")

        while True:
            server_event = json.loads(self.ws.recv())
            event_type = server_event.get("type", "")

            if event_type == "error":
                error = server_event.get("error", {})
                message = error.get("message") or server_event.get("message") or "알 수 없는 오류"
                raise RuntimeError(f"Realtime API 오류: {message}")

            if event_type != "response.done":
                continue

            response = server_event.get("response", {})
            function_calls = self._extract_function_calls(response)
            if function_calls:
                for function_call in function_calls:
                    self._handle_function_call(function_call)
                self._send({"type": "response.create"})
                continue

            assistant_text = self._extract_assistant_text(response)
            if assistant_text:
                return assistant_text

            status = response.get("status", "unknown")
            return f"응답을 받았지만 텍스트를 추출하지 못했습니다. status={status}"

    def _extract_function_calls(self, response: dict[str, Any]) -> list[dict[str, Any]]:
        outputs = response.get("output", [])
        return [item for item in outputs if item.get("type") == "function_call"]

    def _handle_function_call(self, function_call: dict[str, Any]) -> None:
        tool_name = str(function_call.get("name", ""))
        call_id = str(function_call.get("call_id", ""))
        raw_arguments = function_call.get("arguments", "{}")

        try:
            arguments = json.loads(raw_arguments)
        except json.JSONDecodeError:
            arguments = {}

        tool = self.registry.get(tool_name)
        if tool is None:
            result = {"ok": False, "message": f"등록되지 않은 tool입니다: {tool_name}", "data": {}}
        else:
            action = str(arguments.get("action", ""))
            payload = {key: value for key, value in arguments.items() if key != "action"}
            result = tool.execute(action, payload)

        self._send(
            {
                "type": "conversation.item.create",
                "item": {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": json.dumps(result, ensure_ascii=False),
                },
            }
        )

    def _extract_assistant_text(self, response: dict[str, Any]) -> str:
        texts: list[str] = []
        for item in response.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                text = self._extract_text_from_content(content)
                if text:
                    texts.append(text)
        return "\n".join(texts).strip()

    def _extract_text_from_content(self, content: dict[str, Any]) -> str:
        for key in ("text", "transcript", "output_text"):
            value = content.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def _send(self, event: dict[str, Any]) -> None:
        if self.ws is None:
            raise RuntimeError("WebSocket이 연결되지 않았습니다.")
        self.ws.send(json.dumps(event, ensure_ascii=False))


def main() -> None:
    client = RealtimeChatClient()
    client.run()


if __name__ == "__main__":
    main()
