from __future__ import annotations

import base64
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import websockets
from websockets.client import WebSocketClientProtocol
from session_prompt import RESPONSE_LANGUAGES, response_language_instruction


EventHandler = Callable[[dict[str, Any]], Awaitable[None]]

LANGUAGE_SCOPES = ("persistent", "session", "next_session")
_LANGUAGE_TOOL = {
    "type": "function",
    "name": "set_response_language",
    "description": (
        "사용자가 명시적으로 답변 언어 설정을 바꿀 때만 사용한다. "
        "앞으로 또는 다음부턴 persistent, 이번 대화만 session, 다음 대화부터 next_session. "
        "한 번 번역하거나 특정 언어로 입력한 것만으로는 호출하지 않는다."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "language": {"type": "string", "enum": list(RESPONSE_LANGUAGES)},
            "scope": {"type": "string", "enum": list(LANGUAGE_SCOPES)},
        },
        "required": ["language", "scope"],
        "additionalProperties": False,
    },
}


# Realtime 연결에 필요한 최소 설정 묶음입니다.
@dataclass(slots=True, frozen=True)
class RealtimeClientOptions:
    api_key: str
    model: str
    voice: str
    language: str
    transcription_prompt: str
    instructions: str
    barge_in_enabled: bool
    vad_threshold: float = 0.5
    vad_prefix_padding_ms: int = 300
    vad_silence_duration_ms: int = 350
    transcribe_model: str = "gpt-4o-mini-transcribe"
    # Realtime 추론 강도 (빈 문자열이면 미전송)
    reasoning_effort: str = "medium"
    tools: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    output_modality: Literal["audio", "text"] = "audio"
    response_language: str | None = None


class RealtimeClient:
    # OpenAI Realtime WebSocket 통신 전담 계층입니다.
    # 현재는 음성 입력과 음성 출력 이벤트를 다루고, 화면 출력 방식은 상위 계층에서 결정합니다.
    def __init__(self, options: RealtimeClientOptions) -> None:
        self._options = options
        self._socket: WebSocketClientProtocol | None = None

    def instructions_for_language(self, code: str) -> str:
        # Retain the exact profile, memory and speech rules. Only our leading
        # language block can be replaced by a subsequent instructions update.
        body = self._options.instructions
        if self._options.response_language is not None:
            prefix = response_language_instruction(self._options.response_language) + "\n\n"
            body = body.removeprefix(prefix)
        return response_language_instruction(code) + "\n\n" + body

    # 소켓 연결을 만들고 세션 기본값을 서버에 적용합니다.
    async def connect(self) -> None:
        if self._socket is not None:
            raise RuntimeError("Realtime 클라이언트가 이미 연결되어 있습니다.")

        url = f"wss://api.openai.com/v1/realtime?model={self._options.model}"
        # Never include tool arguments, results or credentials in debug wire logs.
        transport = {}
        if any(tool.get("name") == "search_web" for tool in self._options.tools):
            logger = logging.Logger("mindmate.realtime.transport")
            logger.disabled = True
            transport["logger"] = logger
        self._socket = await websockets.connect(
            url, **transport,
            additional_headers={
                "Authorization": f"Bearer {self._options.api_key}",
            },
        )

        code = self._options.response_language
        transcription_config: dict[str, Any] = {"model": self._options.transcribe_model}
        if code is None and self._options.language:
            transcription_config["language"] = self._options.language
        if self._options.transcription_prompt:
            transcription_config["prompt"] = self._options.transcription_prompt

        session: dict[str, Any] = {
            "type": "realtime",
            "model": self._options.model,
            "instructions": (self.instructions_for_language(code) if code is not None
                             else self._options.instructions),
            "output_modalities": [self._options.output_modality],
            "audio": {
                "input": {
                    "format": {
                        "type": "audio/pcm",
                        "rate": 24000,
                    },
                    "transcription": transcription_config,
                    "turn_detection": {
                        "type": "server_vad",
                        "threshold": self._options.vad_threshold,
                        "create_response": False,
                        "interrupt_response": self._options.barge_in_enabled,
                        "prefix_padding_ms": self._options.vad_prefix_padding_ms,
                        "silence_duration_ms": self._options.vad_silence_duration_ms,
                    },
                },
                "output": {
                    "format": {
                        "type": "audio/pcm",
                        "rate": 24000,
                    },
                    "voice": self._options.voice,
                },
            },
        }

        if self._options.output_modality == "text":
            session["audio"].pop("output")

        if self._options.reasoning_effort:
            session["reasoning"] = {"effort": self._options.reasoning_effort}

        tools = list(self._options.tools)
        if code is not None:
            tools = [tool for tool in tools if tool.get("name") != _LANGUAGE_TOOL["name"]]
            tools.append(_LANGUAGE_TOOL)
        if tools:
            session["tools"] = tools
            session["tool_choice"] = "auto"

        await self.send_event({"type": "session.update", "session": session})

    async def close(self) -> None:
        if self._socket is not None:
            await self._socket.close()
            self._socket = None

    # PCM16 바이트를 base64로 인코딩해서 Realtime 입력 오디오 버퍼로 전송합니다.
    async def send_input_audio(self, pcm16: bytes) -> None:
        await self.send_event(
            {
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(pcm16).decode("ascii"),
            }
        )

    async def truncate_conversation_item(
        self,
        item_id: str,
        content_index: int,
        audio_end_ms: int,
    ) -> None:
        await self.send_event(
            {
                "type": "conversation.item.truncate",
                "item_id": item_id,
                "content_index": content_index,
                "audio_end_ms": max(0, audio_end_ms),
            }
        )

    async def create_response(self, *, metadata: dict[str, str] | None = None,
                              event_id: str | None = None) -> None:
        await self.send_event(
            {
                "type": "response.create",
                **({'event_id': event_id} if event_id is not None else {}),
                "response": {
                    "output_modalities": [self._options.output_modality],
                    **({'metadata': metadata} if metadata is not None else {}),
                },
            }
        )

    # 서버 이벤트를 계속 수신해서 바깥 처리 함수로 넘깁니다.
    # 이벤트를 화면에 어떻게 보여줄지는 이 클래스가 아니라 상위 계층에서 결정합니다.
    async def receive_forever(self, handler: EventHandler) -> None:
        socket = self._require_socket()

        async for message in socket:
            event = json.loads(message)
            if not isinstance(event, dict):
                continue
            await handler(event)

    # Realtime API에 원시 이벤트를 JSON 형태로 전송합니다.
    async def send_event(self, event: dict[str, Any]) -> None:
        socket = self._require_socket()
        await socket.send(json.dumps(event))

    def _require_socket(self) -> WebSocketClientProtocol:
        if self._socket is None:
            raise RuntimeError("Realtime 클라이언트가 아직 연결되지 않았습니다.")
        return self._socket
