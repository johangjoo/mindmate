"""Test the product TTS pipeline without a microphone, speaker or network."""
import asyncio
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from console_session import run_console_session
from reply_language import spoken_passages
from test_gesture_session import FakeAudio, FakeClient, until
from ui_bridge import KioskBridge


class DemoSpeech(unittest.IsolatedAsyncioTestCase):
    def test_split_languages_without_breaking_numbers_or_single_language(self):
        for text in ("1.25초 후에 만나요. 더 물어보세요.", "これは一つ。これは二つ。"):
            self.assertEqual(spoken_passages("auto", text), [("auto", text)])
        self.assertEqual(spoken_passages("ko", "안녕하세요. 1.25초예요.\n何ですか？알겠어요."),
                         [("ko", "안녕하세요. 1.25초예요."), ("ja", "何ですか？"), ("ko", "알겠어요.")])

    async def run_turn(self, status="completed", model="qwen-1.7b"):
        client, audio, ui = FakeClient(), FakeAudio(), KioskBridge("study")
        commands = []
        audio.output_counts = lambda: dict(queued=sum(map(len, audio.queued))//2,
                                           sent=sum(map(len, audio.queued))//2 if not audio.buffered else 0,
                                           discarded=0, underflows=0, rate=24000)
        class Voice:
            tts_model = model
            expected_sample_rate = 24000
            def with_response_language(self, code):
                async def stream_pcm(text, **kwargs):
                    commands.append((code, text))
                    yield bytes(2000)
                return SimpleNamespace(tts_model=self.tts_model, expected_sample_rate=24000,
                                       stream_pcm=stream_pcm)

        language = SimpleNamespace(code="ko", finish=Mock())
        control = asyncio.Queue()
        with patch("console_session.poll_console_command", return_value=None):
            task = asyncio.create_task(run_console_session(
                client, audio, 30, False, tts_client=Voice(), ui=ui,
                session_control=control, language_session=language, ease_qwen_ending=True))
            try:
                await until(lambda: client.connect.called)
                await client.events.put(dict(type="response.created", response={"id":"r"}))
                await client.events.put(dict(type="response.output_text.done", text="부분 응답"))
                parts = ["질문입니다.\n自己紹介をお願いしま", "す。\n기다릴게요."]
                message = dict(type="message", role="assistant", status=status, content=[
                    dict(type="output_text", text=part) for part in parts])
                await client.events.put(dict(type="response.done", response=dict(
                    id="r", status=status, output=[message])))
                await until(lambda: ui.state.get("playback_check",{}).get("state") in
                            ("queued", "response_incomplete"))
                if status == "completed":
                    audio.buffered = 0
                    await until(lambda: ui.state["playback_check"]["state"] == "drained")
                snapshot = ui.state["playback_check"]
            finally:
                await control.put("sleep")
                result = await asyncio.wait_for(task, 2)
        return commands, snapshot, result[1]

    async def test_final_text_wins_and_one_raw_message_speaks_in_order(self):
        commands, counts, turns = await self.run_turn()
        self.assertEqual(commands, [("ko","질문입니다."), ("ja","自己紹介をお願いします。"), ("ko","기다릴게요.")])
        self.assertEqual(turns, [dict(role="assistant", text="질문입니다.\n自己紹介をお願いします。\n기다릴게요.")])
        self.assertEqual(counts["complete"], 3)
        self.assertEqual(counts["received_bytes"], 6000)
        self.assertEqual(counts["sent"], 3000)
        self.assertEqual(counts["discarded"], 0)
        self.assertNotIn("질문", str(counts))

    async def test_incomplete_response_never_speaks_or_saves_the_partial_text(self):
        commands, counts, turns = await self.run_turn("incomplete")
        self.assertEqual((commands, turns), ([], []))
        self.assertEqual(counts["errors"], 1)

    async def test_voxcpm_preserves_mixed_passages_and_stream_counts(self):
        commands, counts, turns = await self.run_turn(model="voxcpm2")
        self.assertEqual(commands, [("ko", "질문입니다."), ("ja", "自己紹介をお願いします。"), ("ko", "기다릴게요.")])
        self.assertEqual(len(turns), 1)
        self.assertEqual(counts["received_bytes"], 6000)
        self.assertEqual(counts["emitted_bytes"], 6000)
        self.assertEqual(counts["complete"], 3)
