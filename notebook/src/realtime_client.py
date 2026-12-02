from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import websockets
from websockets.client import WebSocketClientProtocol


EventHandler = Callable[[dict[str, Any]], Awaitable[None]]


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
    reasoning_effort: str = "low"
    tools: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    output_modality: Literal["audio", "text"] = "audio"


class RealtimeClient:
    # OpenAI Realtime WebSocket 통신 전담 계층입니다.
    # 현재는 음성 입력과 음성 출력 이벤트를 다루고, 화면 출력 방식은 상위 계층에서 결정합니다.
    def __init__(self, options: RealtimeClientOptions) -> None:
        self._options = options
        self._socket: WebSocketClientProtocol | None = None

    # 소켓 연결을 만들고 세션 기본값을 서버에 적용합니다.
    async def connect(self) -> None:
        if self._socket is not None:
            raise RuntimeError("Realtime 클라이언트가 이미 연결되어 있습니다.")

        url = f"wss://api.openai.com/v1/realtime?model={self._options.model}"
        self._socket = await websockets.connect(
            url,
            additional_headers={
                "Authorization": f"Bearer {self._options.api_key}",
            },
        )

        transcription_config: dict[str, Any] = {
            "model": self._options.transcribe_model,
            "language": self._options.language,
        }
        if self._options.transcription_prompt:
            transcription_config["prompt"] = self._options.transcription_prompt

        session: dict[str, Any] = {
            "type": "realtime",
            "model": self._options.model,
            "instructions": self._options.instructions,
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

        if self._options.tools:
            session["tools"] = list(self._options.tools)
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
