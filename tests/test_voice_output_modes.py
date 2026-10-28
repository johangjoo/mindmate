from __future__ import annotations

import asyncio
import json
import sys
import threading
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
sys.path.insert(0, str(PROJECT_ROOT / "tts_experiments" / "cosyvoice3"))

from config import read_output_mode  # noqa: E402
from console_session import _is_farewell, _is_interrupt_only  # noqa: E402
from realtime_client import RealtimeClient, RealtimeClientOptions  # noqa: E402
from spoken_response import add_spoken_tts_instructions, prepare_spoken_tts_text, split_spoken_tts_text  # noqa: E402
from tts_client import CosyVoiceTTSClient  # noqa: E402
from tts_server import TTSState, load_speaker_profiles  # noqa: E402


class FakeSocket:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []
        self.closed = False

    async def send(self, message: str) -> None:
        self.events.append(json.loads(message))

    async def close(self) -> None:
        self.closed = True


def make_options(output_modality: str) -> RealtimeClientOptions:
    return RealtimeClientOptions(
        api_key="test-key",
        model="gpt-realtime-2",
        voice="marin",
        language="ko",
        transcription_prompt="",
        instructions="test",
        barge_in_enabled=False,
        output_modality=output_modality,  # type: ignore[arg-type]
    )


class RealtimeOutputModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_audio_mode_is_preserved(self) -> None:
        socket = FakeSocket()
        with patch("realtime_client.websockets.connect", new=AsyncMock(return_value=socket)):
            client = RealtimeClient(make_options("audio"))
            await client.connect()
            await client.create_response()

        session = socket.events[0]["session"]
        self.assertEqual(session["output_modalities"], ["audio"])
        self.assertIn("output", session["audio"])
        self.assertEqual(socket.events[1]["response"]["output_modalities"], ["audio"])

    async def test_tts_mode_requests_text_without_realtime_audio_output(self) -> None:
        socket = FakeSocket()
        with patch("realtime_client.websockets.connect", new=AsyncMock(return_value=socket)):
            client = RealtimeClient(make_options("text"))
            await client.connect()
            await client.create_response()

        session = socket.events[0]["session"]
        self.assertEqual(session["output_modalities"], ["text"])
        self.assertNotIn("output", session["audio"])
        self.assertIn("input", session["audio"])
        self.assertEqual(socket.events[1]["response"]["output_modalities"], ["text"])

    def test_output_mode_validation(self) -> None:
        self.assertEqual(read_output_mode(" realtime_audio "), "realtime_audio")
        self.assertEqual(read_output_mode("COSYVOICE_TTS"), "cosyvoice_tts")
        with self.assertRaises(RuntimeError):
            read_output_mode("unknown")

    def test_farewell_command_recognition(self) -> None:
        for transcript in ("그만할게", "이제 그만", "대화 종료", "종료"):
            with self.subTest(transcript=transcript):
                self.assertTrue(_is_farewell(transcript))

        for transcript in ("그만", "그만큼 중요해", "그만한 이유가 있어", "계속 이야기해줘"):
            with self.subTest(transcript=transcript):
                self.assertFalse(_is_farewell(transcript))

    def test_tts_interrupt_only_commands(self) -> None:
        for transcript in ("그만", "잠깐", "잠깐만", "멈춰", "멈춰 줘"):
            with self.subTest(transcript=transcript):
                self.assertTrue(_is_interrupt_only(transcript))

        self.assertFalse(_is_interrupt_only("그 얘기가 아니야"))

    def test_spoken_tts_response_rules_and_cleanup(self) -> None:
        instructions = add_spoken_tts_instructions("기본 지시")
        self.assertIn("외부 TTS 음성 출력 최우선 규칙", instructions)

        formatted = (
            "[요리사] 1) 간장계란밥(기본 버전)\n"
            "재료: 밥, 계란 2개\n"
            "순서: 밥을 데우고 계란을 익혀서 섞어 먹으면 됩니다."
        )
        spoken = prepare_spoken_tts_text(formatted)
        for forbidden in ("[요리사]", "1)", ")", "(", ":", "\n"):
            self.assertNotIn(forbidden, spoken)

    def test_long_answer_keeps_ending_and_splits_at_sentences(self) -> None:
        long_text = "재료를 손질하고 천천히 볶아. " * 30 + "마지막에는 꼭 불을 꺼줘."
        spoken = prepare_spoken_tts_text(long_text)
        chunks = split_spoken_tts_text(spoken, max_chars=80)
        self.assertEqual(" ".join(chunks), spoken)
        self.assertTrue(chunks[-1].endswith("마지막에는 꼭 불을 꺼줘"))
        self.assertTrue(all(len(chunk) <= 80 for chunk in chunks))
        self.assertTrue(all(chunk.endswith(".") for chunk in chunks[:-1]))
        self.assertNotIn("더 필요하면 이어서 말해줄게", spoken)

    def test_unpunctuated_tts_text_is_not_lost(self) -> None:
        for text in ("긴설명" * 90, "말로 이어지는 긴 설명 " * 40):
            with self.subTest(text=text[:20]):
                chunks = split_spoken_tts_text(text, max_chars=80)
                self.assertEqual("".join(chunks).replace(" ", ""), text.replace(" ", ""))
                self.assertTrue(all(0 < len(chunk) <= 80 for chunk in chunks))
        self.assertEqual(split_spoken_tts_text("  "), [])
        with self.assertRaises(ValueError):
            split_spoken_tts_text("말", max_chars=0)


class StubTTSHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    pcm = b"\x01\x00\x02\x00" * 128
    last_payload: dict[str, object] = {}

    def do_GET(self) -> None:
        body = json.dumps({"status": "ready", "model": "stub"}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).last_payload = payload
        if payload.get("text") != "hello" or payload.get("character_id") != "study":
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(self.pcm)))
        self.send_header("X-Sample-Rate", "24000")
        self.end_headers()
        self.wfile.write(self.pcm)

    def log_message(self, format: str, *args: object) -> None:
        return


class TTSClientTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), StubTTSHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    async def test_health_and_pcm_stream(self) -> None:
        host, port = self.server.server_address
        client = CosyVoiceTTSClient(f"http://{host}:{port}")
        health = await client.verify()
        chunks = [chunk async for chunk in client.stream_pcm("hello", character_id="study")]
        self.assertEqual(health["model"], "stub")
        self.assertEqual(b"".join(chunks), StubTTSHandler.pcm)
        self.assertEqual(StubTTSHandler.last_payload["character_id"], "study")


class SpeakerProfileTests(unittest.TestCase):
    def test_study_voice_profile_and_fallback(self) -> None:
        template_path = (
            PROJECT_ROOT
            / "tts_experiments"
            / "cosyvoice3"
            / "speaker_profiles"
            / "voices.example.json"
        )
        # Keep the test independent of private reference recordings.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        fixture_root = Path(temporary.name)
        (fixture_root / "speaker_profiles").mkdir()
        (fixture_root / "inputs").mkdir()
        profile_path = fixture_root / "speaker_profiles" / "voices.json"
        profile_path.write_text(template_path.read_text(encoding="utf-8"), encoding="utf-8")
        for speaker in ("study_voice", "cooking_voice"):
            (fixture_root / "inputs" / f"{speaker}.wav").write_bytes(b"test-reference")
            (profile_path.parent / f"{speaker}.txt").write_text("테스트 참조 문장입니다.", encoding="utf-8")
        profiles, default_character_id = load_speaker_profiles(profile_path)
        state = TTSState(
            model=object(),
            torch=object(),
            profiles=profiles,
            default_character_id=default_character_id,
        )

        self.assertEqual(default_character_id, "study")
        self.assertEqual(profiles["study"].speaker_id, "study_voice")
        self.assertEqual(profiles["cooking"].speaker_id, "cooking_voice")
        self.assertEqual(state.resolve_profile("study").speaker_id, "study_voice")
        self.assertEqual(state.resolve_profile("cooking").speaker_id, "cooking_voice")
        self.assertEqual(state.resolve_profile("unknown").speaker_id, "study_voice")


if __name__ == "__main__":
    unittest.main()
