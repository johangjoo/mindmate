"""Duplex handoff with fake clocks and generated PCM, no devices or services."""
import asyncio
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import console_session as session
from test_gesture_session import FakeAudio, FakeClient, until
from ui_bridge import KioskBridge


class Voice:
    tts_model = "qwen-1.7b"
    expected_sample_rate = 24000

    def __init__(self, *chunks):
        self.chunks = chunks
        self.texts = []

    async def stream_pcm(self, text, **kwargs):
        self.texts.append(text)
        for block in self.chunks:
            yield block


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def test_final_release_never_drops_the_short_last_read_or_fades_http_seams(self):
        for count in (1, 25, 288, 289, 4097, 8191):
            pcm = struct.pack("<h", 8192) * count
            voice = Voice(pcm[:511], pcm[511:8192], pcm[8192:])
            output = b"".join([x async for x in session._speech_pcm(voice, "test", "study")])
            self.assertEqual(len(output), len(pcm))
            self.assertEqual(output[:-576], pcm[:-576])
            self.assertEqual(output[-2:], b"\0\0")
            end = list(memoryview(output[-576:]).cast("h"))
            self.assertEqual(end, sorted(end, reverse=True))

    async def test_non_qwen_audio_unchanged(self):
        voice = Voice(b"one", b"two")
        voice.tts_model = "cosyvoice"
        self.assertEqual([x async for x in session._speech_pcm(voice, "test", "study")],
                         [b"one", b"two"])

    async def start(self):
        self.now = 10.0
        self.api, self.audio = FakeClient(), FakeAudio()
        self.ui = KioskBridge("study")
        self.voice = Voice(b"\x01\x02" * 500, b"\x03\x04")
        clock = SimpleNamespace(time=lambda: 1000 + self.now, monotonic=lambda: self.now)
        self.enterContext(patch.object(session, "time", clock))
        self.enterContext(patch.object(session, "poll_console_command", return_value=None))
        control = asyncio.Queue()
        task = asyncio.create_task(session.run_console_session(
            self.api, self.audio, 30, False, tts_client=self.voice, ui=self.ui,
            session_control=control, playback_guard_seconds=.08))

        async def finish():
            await control.put("sleep")
            await asyncio.wait_for(task, 2)

        self.addAsyncCleanup(finish)
        await until(lambda: self.api.connect.called)

    async def input(self, data, at):
        await self.audio.input.put(SimpleNamespace(pcm16=data, captured_at=1000+at))
        await until(self.audio.input.empty)

    async def test_queued_audio_echo_block_and_fast_reply_match_listening_indicator(self):
        await self.start()
        await self.api.events.put(dict(type="response.output_text.done", text="네, 알겠습니다."))
        await self.api.events.put(dict(type="response.done", response={"id":"r","output":[]}))
        await until(lambda: sum(map(len, self.audio.queued)) == 1002)
        self.assertEqual(self.voice.texts, ["네, 알겠습니다."])
        self.assertEqual(sum(map(len, self.audio.queued)), 1002)
        self.audio.buffered = .10
        await self.input(b"speaking", 10.)
        self.now = 10.11
        self.audio.buffered = 0
        await self.input(b"echo", 10.11)
        self.assertEqual(self.ui.state["mode"], "speaking")
        self.now = 10.20
        await until(lambda: self.ui.state["mode"] == "listening")
        await self.input(b"late echo", 10.05)
        await self.input(b"first syllable", 10.19)
        self.api.send_input_audio.assert_awaited_once_with(b"first syllable")

    async def test_silent_response_does_not_mute_the_next_word(self):
        await self.start()
        await self.api.events.put(dict(type="response.done", response={"id":"r","output":[]}))
        await until(self.api.events.empty)
        await self.input(b"first word", 10.)
        self.api.send_input_audio.assert_awaited_once_with(b"first word")
