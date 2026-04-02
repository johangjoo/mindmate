"""마이크로 녹음하고 스피커로 재생하는 음성 테스트용 Realtime 클라이언트."""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs) -> bool:
        return False

try:
    import pyaudio
except ImportError:
    print("pyaudio is not installed.")
    print("Install command: pip install pyaudio")
    print("On Windows, you may need: pip install pipwin && pipwin install pyaudio")
    sys.exit(1)

try:
    from websocket import WebSocket, create_connection
except ImportError:
    print("websocket-client is not installed.")
    print("Install command: pip install websocket-client")
    sys.exit(1)


def _resolve_env_path() -> Path:
    """읽어 올 .env 파일 위치를 찾는다."""
    base_dir = Path(__file__).resolve().parent
    candidates = [
        base_dir / ".env",
        base_dir.parent / ".env",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[-1]


_ENV_PATH = _resolve_env_path()
load_dotenv(_ENV_PATH)

API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
MODEL = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime").strip() or "gpt-realtime"
VOICE = os.getenv("OPENAI_VOICE", "alloy").strip() or "alloy"

SAMPLE_RATE = 24_000
CHANNELS = 1
FORMAT = pyaudio.paInt16
CHUNK_FRAMES = 2048
WS_URL = f"wss://api.openai.com/v1/realtime?model={MODEL}"


def _build_session_update() -> dict:
    """음성 테스트에 사용할 session.update 이벤트를 만든다."""
    return {
        "type": "session.update",
        "session": {
            "instructions": (
                "You are MindMate, a warm and concise voice assistant. "
                "Reply naturally, avoid repetitive greetings, "
                "and use tools only when they are genuinely needed."
            ),
            "modalities": ["text", "audio"],
            "input_audio_format": "pcm16",
            "output_audio_format": "pcm16",
            "input_audio_transcription": {
                "model": "whisper-1",
            },
            "turn_detection": None,
            "voice": VOICE,
        },
    }


class ManualVoiceRealtimeClient:
    """녹음, 전송, 응답 재생까지 한 파일에서 처리하는 수동 음성 테스트 클라이언트."""

    def __init__(self) -> None:
        self.ws: WebSocket | None = None

    def run(self) -> None:
        """연결을 열고, 녹음-전송-응답 반복 루프를 실행한다."""
        if not API_KEY:
            raise RuntimeError(f"OPENAI_API_KEY is missing. Check {_ENV_PATH}.")

        print("=" * 50)
        print("  MindMate Voice Test")
        print(f"  Model: {MODEL}")
        print(f"  Voice: {VOICE}")
        print("  Press Enter to start recording, and Enter again to send.")
        print("  Quit: q")
        print("=" * 50)

        self.ws = self._connect()
        self._send_session_update()

        try:
            while True:
                command = input("voice > ").strip().lower()
                if command in {"q", "quit", "exit"}:
                    break

                audio_bytes = self._record_until_enter()
                if not audio_bytes:
                    print("[AUDIO] No audio was captured. Please try again.")
                    continue

                self._send_input_audio(audio_bytes)
                transcript = self._wait_for_assistant_response()
                if transcript:
                    print(f"\n[ASSISTANT] {transcript}")
        finally:
            if self.ws is not None:
                self.ws.close()
                print("[WS] Connection closed")

    def _connect(self) -> WebSocket:
        """Realtime API 서버와 WebSocket 연결을 연다."""
        print("[WS] Connecting to server...")
        ws = create_connection(
            WS_URL,
            header=[
                f"Authorization: Bearer {API_KEY}",
                "OpenAI-Beta: realtime=v1",
            ],
        )
        while True:
            event = json.loads(ws.recv())
            event_type = event.get("type", "")
            if event_type == "error":
                self._raise_realtime_error(event)
            if event_type == "session.created":
                session_id = event.get("session", {}).get("id", "?")
                print(f"[SESSION] Created (id: {session_id})")
                return ws

    def _send_session_update(self) -> None:
        """연결 직후 세션 설정을 서버로 보낸다."""
        event = _build_session_update()
        print("[SESSION] Sending session.update (manual turn mode, VAD off)")
        self._send(event)

        while True:
            server_event = json.loads(self.ws.recv())  # type: ignore[union-attr]
            event_type = server_event.get("type", "")
            if event_type == "error":
                self._raise_realtime_error(server_event)
            if event_type == "session.updated":
                print("[SESSION] Updated")
                return

    def _record_until_enter(self) -> bytes:
        """Enter를 다시 누를 때까지 마이크 입력을 녹음한다."""
        frames: list[bytes] = []
        stop_event = threading.Event()
        capture_error: OSError | None = None
        pa = pyaudio.PyAudio()
        stream = None
        try:
            stream = pa.open(
                format=FORMAT,
                channels=CHANNELS,
                rate=SAMPLE_RATE,
                input=True,
                frames_per_buffer=CHUNK_FRAMES,
            )

            def _capture() -> None:
                nonlocal capture_error
                while not stop_event.is_set():
                    try:
                        data = stream.read(CHUNK_FRAMES, exception_on_overflow=False)
                        frames.append(data)
                    except OSError as exc:
                        capture_error = exc
                        stop_event.set()
                        print(f"[AUDIO] Microphone read error: {exc}")
                        break

            worker = threading.Thread(target=_capture, daemon=True)
            print("[AUDIO] Recording started. Press Enter to stop.")
            worker.start()
            input()
            stop_event.set()
            worker.join(timeout=2)
        finally:
            if stream is not None:
                self._close_audio_stream(stream)
            pa.terminate()

        if capture_error is not None and not frames:
            return b""

        audio = b"".join(frames)
        duration = len(audio) / (SAMPLE_RATE * 2)
        print(f"[AUDIO] Recording finished: {len(audio)} bytes ({duration:.1f}s)")
        return audio

    def _send_input_audio(self, audio_bytes: bytes) -> None:
        """녹음한 오디오를 서버가 이해하는 입력 버퍼 이벤트로 전송한다."""
        print("[AUDIO] Clearing input buffer")
        self._send({"type": "input_audio_buffer.clear"})
        self._wait_for_event("input_audio_buffer.cleared")

        chunk_size = 24_000
        total_sent = 0
        for start in range(0, len(audio_bytes), chunk_size):
            chunk = audio_bytes[start : start + chunk_size]
            encoded = base64.b64encode(chunk).decode("ascii")
            self._send({"type": "input_audio_buffer.append", "audio": encoded})
            total_sent += len(chunk)

        print(f"[AUDIO] Sent audio: {total_sent} bytes")
        self._send({"type": "input_audio_buffer.commit"})
        self._wait_for_event("input_audio_buffer.committed")
        self._send({"type": "response.create"})

    def _wait_for_event(self, target_event_type: str) -> None:
        """원하는 타입의 이벤트가 올 때까지 계속 기다린다."""
        if self.ws is None:
            raise RuntimeError("WebSocket is not connected.")

        while True:
            server_event = json.loads(self.ws.recv())
            event_type = server_event.get("type", "")
            if event_type == "error":
                self._raise_realtime_error(server_event)
            if event_type == target_event_type:
                return

    def _wait_for_assistant_response(self) -> str:
        """응답이 끝날 때까지 텍스트/오디오 결과를 모은 뒤 반환한다."""
        if self.ws is None:
            raise RuntimeError("WebSocket is not connected.")

        transcript_parts: list[str] = []
        audio_chunks: list[bytes] = []
        final_transcript = ""

        while True:
            server_event = json.loads(self.ws.recv())
            event_type = server_event.get("type", "")

            if event_type == "error":
                self._raise_realtime_error(server_event)

            if event_type == "conversation.item.input_audio_transcription.completed":
                user_heard = str(server_event.get("transcript", "")).strip()
                if user_heard:
                    print(f"[USER] {user_heard}")
                continue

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
                    print(delta, end="", flush=True)
                continue

            if event_type in {
                "response.output_audio_transcript.done",
                "response.audio_transcript.done",
            }:
                transcript = str(server_event.get("transcript", "")).strip()
                if transcript:
                    final_transcript = transcript
                continue

            if event_type != "response.done":
                continue

            response = server_event.get("response", {})
            status = response.get("status", "unknown")
            print(f"\n[RESPONSE] Done (status: {status})")

            if audio_chunks:
                self._play_audio(b"".join(audio_chunks))

            transcript = final_transcript or "".join(transcript_parts).strip()
            if transcript:
                return transcript

            return ""

    def _play_audio(self, audio_bytes: bytes) -> None:
        """응답 오디오를 스피커로 재생한다."""
        pa = pyaudio.PyAudio()
        stream = pa.open(
            format=FORMAT,
            channels=CHANNELS,
            rate=SAMPLE_RATE,
            output=True,
            frames_per_buffer=CHUNK_FRAMES,
        )
        try:
            print(f"[AUDIO] Playing response audio: {len(audio_bytes)} bytes")
            stream.write(audio_bytes)
        finally:
            self._close_audio_stream(stream)
            pa.terminate()

    def _close_audio_stream(self, stream: object) -> None:
        """오디오 스트림을 안전하게 종료한다."""
        is_active = getattr(stream, "is_active", None)
        stop_stream = getattr(stream, "stop_stream", None)
        close_stream = getattr(stream, "close", None)

        try:
            if callable(is_active) and is_active() and callable(stop_stream):
                stop_stream()
        except OSError:
            pass

        try:
            if callable(close_stream):
                close_stream()
        except OSError:
            pass

    def _send(self, event: dict) -> None:
        """이벤트 딕셔너리를 JSON으로 보내는 공통 함수다."""
        if self.ws is None:
            raise RuntimeError("WebSocket is not connected.")
        self.ws.send(json.dumps(event, ensure_ascii=False))

    def _raise_realtime_error(self, server_event: dict) -> None:
        """서버 오류 이벤트를 읽기 쉬운 예외로 바꿔 던진다."""
        error = server_event.get("error", {})
        message = error.get("message") or server_event.get("message") or "Unknown error"
        raise RuntimeError(f"Realtime API error: {message}")


def main() -> None:
    """음성 테스트 클라이언트를 실행한다."""
    client = ManualVoiceRealtimeClient()
    client.run()


if __name__ == "__main__":
    main()
