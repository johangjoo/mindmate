from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

from websocket import WebSocket, WebSocketTimeoutException, create_connection


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.tools.emotion_tool import EmotionTool
from app.tools.memory_tool import MemoryTool
from app.tools.registry import ToolRegistry
from app.tools.schedule_tool import ScheduleTool


ENV_PATH = PROJECT_ROOT / ".env"
SAMPLE_RATE = 24_000
CHANNELS = 1
VOICE = "alloy"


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


class VoiceRealtimeChatClient:
    """Realtime API로 마이크 입력과 스피커 출력을 테스트하는 최소 클라이언트."""

    def __init__(self) -> None:
        load_env()
        self.api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.model = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime").strip() or "gpt-realtime"
        self.ws: WebSocket | None = None
        self.registry = self._build_registry()
        self.sounddevice = self._load_sounddevice()

    def run(self) -> None:
        """터미널 안내에 따라 음성을 녹음하고 응답 오디오를 재생한다."""

        if not self.api_key:
            raise RuntimeError(
                f"OPENAI_API_KEY가 없습니다. {ENV_PATH} 파일에 API 키를 넣어주세요."
            )

        self.ws = self._connect()
        self._send_session_update()

        print("Voice realtime connected.")
        print("Enter 를 누르면 녹음을 시작합니다. 종료하려면 q 를 입력하세요.")

        try:
            while True:
                command = input("voice > ").strip().lower()
                if command in {"q", "quit", "exit"}:
                    break

                self._drain_pending_events()
                audio_bytes = self._record_until_enter()
                if not audio_bytes:
                    print("녹음된 오디오가 없습니다. 다시 시도해주세요.")
                    continue

                self._send_input_audio(audio_bytes)
                answer = self._wait_for_assistant_response()
                if answer:
                    print(f"assistant transcript > {answer}")
        finally:
            if self.ws is not None:
                self.ws.close()

    def _build_registry(self) -> ToolRegistry:
        registry = ToolRegistry()
        registry.register(ScheduleTool())
        registry.register(MemoryTool())
        registry.register(EmotionTool())
        return registry

    def _load_sounddevice(self) -> Any:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError(
                "tests/voice_realtime.py 를 실행하려면 sounddevice 패키지가 필요합니다.\n"
                "설치 예시: pip install sounddevice websocket-client"
            ) from exc
        return sd

    def _connect(self) -> WebSocket:
        url = f"wss://api.openai.com/v1/realtime?model={self.model}"
        ws = create_connection(
            url,
            header=[f"Authorization: Bearer {self.api_key}", "OpenAI-Beta: realtime=v1"],
        )
        # 서버가 연결 직후 session.created 를 보내므로 먼저 소비한다.
        while True:
            event = json.loads(ws.recv())
            etype = event.get("type", "")
            if etype == "error":
                error = event.get("error", {})
                raise RuntimeError(f"연결 오류: {error.get('message', '알 수 없는 오류')}")
            if etype == "session.created":
                break
        return ws

    def _send_session_update(self) -> None: #대화 규칙 세팅
        event = {
            "type": "session.update",
            "session": {
                "instructions": (
                    "You are MindMate, a helpful voice assistant for a capstone project. "
                    "Always respond in Korean regardless of what language the user speaks. "
                    "Do not greet the user at the start of every response. "
                    "Respond directly to what the user just said. "
                    "Use tools when the user asks about schedules, memory, or emotion analysis."
                ),
                "modalities": ["text", "audio"],
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "input_audio_transcription": {
                    "model": "whisper-1",
                },
                "turn_detection": None,
                "voice": VOICE,
                "tools": self._tool_definitions(),
                "tool_choice": "auto",
            },
        }
        self._send(event)
        # session.updated 를 받을 때까지 대기 – 여기서 실패하면 즉시 알 수 있다.
        while True:
            server_event = json.loads(self.ws.recv())  # type: ignore[union-attr]
            etype = server_event.get("type", "")
            if etype == "error":
                self._raise_realtime_error(server_event)
            if etype == "session.updated":
                print("Session configured.")
                break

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

    def _record_until_enter(self) -> bytes:
        import numpy as np

        frames: list[bytes] = []

        def callback(indata, frames_count, time_info, status):
            del frames_count, time_info
            if status:
                print(f"record warning: {status}")
            frames.append(bytes(indata))

        with self.sounddevice.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            latency="high",
            blocksize=4096,
            callback=callback,
        ):
            print("🎙 녹음 중입니다. 말을 마친 뒤 Enter 를 누르세요.")
            input()

        audio = b"".join(frames)
        duration = len(audio) / (SAMPLE_RATE * 2)
        print(f"녹음 완료: {len(audio)} bytes ({duration:.1f}초)")

        if len(audio) > 0:
            pcm = np.frombuffer(audio, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(pcm ** 2)))
            print(f"오디오 레벨 (RMS): {rms:.1f}")
            if rms < 30:
                print("⚠ 경고: 오디오 레벨이 매우 낮습니다. 마이크가 제대로 연결됐는지 확인하세요.")

        return audio

    def _send_input_audio(self, audio_bytes: bytes) -> None:
        self._send({"type": "input_audio_buffer.clear"})
        self._wait_for_input_audio_buffer_cleared()

        chunk_size = 24_000
        total_sent = 0
        for start in range(0, len(audio_bytes), chunk_size):
            chunk = audio_bytes[start : start + chunk_size]
            encoded = base64.b64encode(chunk).decode("ascii")
            self._send({"type": "input_audio_buffer.append", "audio": encoded})
            total_sent += len(chunk)

        print(f"오디오 전송 완료: {total_sent} bytes")
        self._send({"type": "input_audio_buffer.commit"})
        self._wait_for_input_audio_buffer_committed()
        self._send({"type": "response.create"})

    def _wait_for_input_audio_buffer_cleared(self) -> None:
        if self.ws is None:
            raise RuntimeError("WebSocket이 연결되지 않았습니다.")

        while True:
            server_event = json.loads(self.ws.recv())
            event_type = server_event.get("type", "")

            if event_type == "error":
                self._raise_realtime_error(server_event)

            if event_type == "input_audio_buffer.cleared":
                return

    def _wait_for_input_audio_buffer_committed(self) -> None:
        if self.ws is None:
            raise RuntimeError("WebSocket이 연결되지 않았습니다.")

        while True:
            server_event = json.loads(self.ws.recv())
            event_type = server_event.get("type", "")

            if event_type == "error":
                self._raise_realtime_error(server_event)

            if event_type == "input_audio_buffer.committed":
                return

    def _drain_pending_events(self) -> None:
        if self.ws is None:
            raise RuntimeError("WebSocket이 연결되지 않았습니다.")

        self.ws.settimeout(0.1)
        try:
            while True:
                try:
                    raw_event = self.ws.recv()
                except WebSocketTimeoutException:
                    return

                server_event = json.loads(raw_event)
                if server_event.get("type") == "error":
                    print(
                        "stale server event skipped:",
                        server_event.get("error", {}).get("message", "unknown error"),
                    )
        finally:
            self.ws.settimeout(None)

    def _wait_for_assistant_response(self) -> str:
        if self.ws is None:
            raise RuntimeError("WebSocket이 연결되지 않았습니다.")

        import numpy as np

        transcript_parts: list[str] = []
        audio_chunks: list[bytes] = []

        while True:
            server_event = json.loads(self.ws.recv())
            event_type = server_event.get("type", "")

            if event_type == "error":
                self._raise_realtime_error(server_event)

            if event_type in {"response.output_audio.delta", "response.audio.delta"}:
                delta = str(server_event.get("delta", ""))
                if delta:
                    audio_chunks.append(base64.b64decode(delta))
                continue

            if event_type in {
                "response.output_audio_transcript.delta",
                "response.audio_transcript.delta",
            }:
                delta = str(server_event.get("delta", ""))
                if delta:
                    transcript_parts.append(delta)
                continue

            if event_type in {
                "response.output_audio_transcript.done",
                "response.audio_transcript.done",
            }:
                transcript = str(server_event.get("transcript", ""))
                if transcript:
                    transcript_parts.append(transcript)
                continue

            # 사용자 발화 전사 완료 – 모델이 실제로 들은 내용을 출력한다
            if event_type == "conversation.item.input_audio_transcription.completed":
                user_heard = str(server_event.get("transcript", "")).strip()
                if user_heard:
                    print(f"[내 말 인식] {user_heard}")
                continue

            if event_type != "response.done":
                continue

            response = server_event.get("response", {})
            function_calls = self._extract_function_calls(response)
            if function_calls:
                for function_call in function_calls:
                    self._handle_function_call(function_call)
                self._send({"type": "response.create"})
                continue

            audio_bytes = b"".join(audio_chunks)
            if audio_bytes:
                pcm = np.frombuffer(audio_bytes, dtype=np.int16)
                print(f"assistant audio > {len(audio_bytes)} bytes 재생")
                self.sounddevice.play(pcm, SAMPLE_RATE)
                self.sounddevice.wait()
            else:
                print("assistant audio > 수신된 오디오가 없습니다.")

            assistant_text = self._extract_assistant_text(response)
            if assistant_text:
                return assistant_text

            transcript = "".join(transcript_parts).strip()
            if transcript:
                return transcript

            status = response.get("status", "unknown")
            details = response.get("status_details", {})
            if status == "cancelled" and details:
                return f"응답이 취소되었습니다. details={details}"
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

    def _raise_realtime_error(self, server_event: dict[str, Any]) -> None:
        error = server_event.get("error", {})
        message = error.get("message") or server_event.get("message") or "알 수 없는 오류"
        raise RuntimeError(f"Realtime API 오류: {message}")


def main() -> None:
    client = VoiceRealtimeChatClient()
    client.run()


if __name__ == "__main__":
    main()
