from __future__ import annotations

import asyncio
import uuid
import base64
import json
import logging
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
    # gpt-realtime-2.1 추론 강도: minimal | low | medium | high | xhigh (빈 문자열이면 미전송)
    reasoning_effort: str = "medium"
    tools: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    output_modality: Literal["audio", "text"] = "audio"


class RealtimeClient:
    # OpenAI Realtime WebSocket 통신 전담 계층입니다.
    # 현재는 음성 입력과 음성 출력 이벤트를 다루고, 화면 출력 방식은 상위 계층에서 결정합니다.
    def __init__(self, options: RealtimeClientOptions) -> None:
        self._options = options
        self._update = None
        self._socket: WebSocketClientProtocol | None = None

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

        transcription_config: dict[str, Any] = {
            "model": self._options.transcribe_model,
        }
        if self._options.language:
            transcription_config["language"] = self._options.language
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

    async def create_response(self, *, document_input: list[dict[str, Any]] | None = None) -> None:
        response: dict[str, Any] = {"output_modalities": [self._options.output_modality]}
        if document_input is not None:
            # Override only this turn's input. Keep session instructions and output history.
            response.update(input=document_input, tool_choice="none")
        await self.send_event({"type": "response.create", "response": response})

    # 서버 이벤트를 계속 수신해서 바깥 처리 함수로 넘깁니다.
    # 이벤트를 화면에 어떻게 보여줄지는 이 클래스가 아니라 상위 계층에서 결정합니다.
    async def receive_forever(self, handler: EventHandler) -> None:
        socket = self._require_socket()

        # Keep socket reads independent of the serial handler: a tool handler can
        # wait for its own session.updated without reading from the socket twice.
        queue = asyncio.Queue(maxsize=512)

        async def pump():
            try:
                async for message in socket:
                    event = json.loads(message)
                    if not isinstance(event, dict):
                        continue
                    if self._update is not None:
                        token, prompt, received = self._update
                        if not received.done():
                            if (event.get("type") == "session.updated"
                                    and (event.get("session") or {}).get("instructions") == prompt):
                                received.set_result(True)
                            elif (event.get("type") == "error"
                                  and (event.get("error") or {}).get("event_id") == token):
                                received.set_result(False)
                                continue
                    await queue.put(event)
            finally:
                if self._update and not self._update[2].done():
                    self._update[2].set_result(False)
                if not asyncio.current_task().cancelling():
                    await queue.put(None)

        reader = asyncio.create_task(pump())
        try:
            while (event := await queue.get()) is not None:
                await handler(event)
            await reader
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def update_instructions(self, prompt: str, *, timeout=5.0) -> None:
        if self._update is not None:
            raise RuntimeError("Concurrent Realtime update")
        token = "lang_" + uuid.uuid4().hex
        received = asyncio.get_running_loop().create_future()
        self._update = (token, prompt, received)
        try:
            async with asyncio.timeout(timeout):
                await self.send_event({"type":"session.update", "event_id":token,
                                       "session":{"type":"realtime", "instructions":prompt}})
                if not await received:
                    raise RuntimeError("Realtime update not confirmed")
        finally:
            self._update = None

    # Realtime API에 원시 이벤트를 JSON 형태로 전송합니다.
    async def send_event(self, event: dict[str, Any]) -> None:
        socket = self._require_socket()
        await socket.send(json.dumps(event))

    def _require_socket(self) -> WebSocketClientProtocol:
        if self._socket is None:
            raise RuntimeError("Realtime 클라이언트가 아직 연결되지 않았습니다.")
        return self._socket
