"""Synthetic audio events only. No devices, model, session API or storage."""
import asyncio
from contextlib import nullcontext
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

import numpy as np

from mindmate_app.conversation import Conversation
from mindmate_app.tests.test_conversation import Backend, eventually
from console_session import run_console_session
from gesture_input import GestureInput
from ui_bridge import KioskBridge
from wakeword.sherpa_detector import CHUNK_SIZE, SherpaWakeWordDetector


class StudioCaptions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch("console_session.poll_console_command", return_value=None))
        self.ui = KioskBridge()
        self.ui.studio = True
        self.ui.studio_event = Mock()

    async def test_partial_asr_and_acceptance_keep_live_wake_handoff(self):
        mic = self.enterContext(patch("wakeword.sherpa_detector.sd.InputStream", return_value=nullcontext()))
        recognizer = Mock()
        recognizer.is_ready.return_value = recognizer.is_endpoint.return_value = False
        recognizer.get_result.side_effect = ["", "마인드", "마인드", "마인드 메이트야"]
        backend = Backend()
        backend.block = True
        with patch.object(SherpaWakeWordDetector, "_resolve_model_dir"), \
                patch.object(SherpaWakeWordDetector, "_build_recognizer", return_value=recognizer):
            backend.detector = SherpaWakeWordDetector(("마인드메이트야",), None, prefer_name=True, debounce_seconds=0)
        backend.detector.active = False
        config = SimpleNamespace(output_mode="cosyvoice_tts", memory_user_id="demo",
                                 profile=SimpleNamespace(voice="default"))
        engine = Conversation(config, self.ui, None, backend=backend)
        task = asyncio.create_task(engine.run())
        try:
            engine.set_wake(True)
            await eventually(lambda: mic.called)
            for _ in range(4):
                mic.call_args.kwargs["callback"](np.zeros((CHUNK_SIZE, 1), np.float32), CHUNK_SIZE, None, None)
            await eventually(lambda: backend.sessions)
            self.assertEqual(self.ui.studio_event.call_args_list, [
                call("wake", "마인드"), call("wake", "마인드 메이트야"), call("wake_match", "마인드메이트야")])
            self.assertFalse(self.ui.state["wake_testing"])
            self.assertIsNone(backend.detector._on_partial)
            self.assertEqual(mic.call_count, 1)
        finally:
            await engine.close()
            await task

    async def start_session(self, **kwargs):
        ready = asyncio.Event()

        async def receive(handle):
            self.handle = handle
            ready.set()
            await asyncio.Event().wait()

        self.mic = asyncio.Queue()
        self.client = SimpleNamespace(connect=AsyncMock(), close=AsyncMock(), send_event=AsyncMock(),
                                      send_input_audio=AsyncMock(),
                                      create_response=AsyncMock(), receive_forever=receive)
        self.audio = SimpleNamespace(
            start=AsyncMock(), stop=AsyncMock(), set_status_callback=Mock(),
            read_input_chunk=self.mic.get, get_buffered_output_duration=Mock(return_value=0),
            reset_output_tracking=Mock(), clear_output_audio=Mock(), queue_output_audio=Mock(return_value=.05),
            get_played_output_duration_ms=Mock(return_value=50))
        self.control = asyncio.Queue()
        self.task = asyncio.create_task(run_console_session(
            self.client, self.audio, 60, False, ui=self.ui, session_control=self.control, **kwargs))
        self.addAsyncCleanup(self.stop_session)
        await asyncio.wait_for(ready.wait(), 2)

    async def stop_session(self):
        self.control.put_nowait("sleep")
        await asyncio.wait_for(self.task, 2)

    async def test_accepted_transcript_and_streamed_realtime_reply(self):
        await self.start_session()
        for transcript in ("배경 소음", "어제 어디까지 했지?"):
            await self.handle(dict(type="conversation.item.input_audio_transcription.completed", transcript=transcript))
        for delta in ("2장", "까지"):
            await self.handle(dict(type="response.output_audio_transcript.delta", delta=delta))
        await self.handle(dict(type="response.output_audio_transcript.done", transcript="2장까지 했어."))
        await self.handle(dict(type="response.output_audio_transcript.delta", delta="다음은"))
        self.assertEqual(self.ui.studio_event.call_args_list, [
            call("user", "어제 어디까지 했지?"), call("assistant", "2장"), call("assistant", "2장까지"),
            call("assistant", "2장까지 했어."), call("assistant", "다음은")])

    async def test_personal_voice_waits_for_first_pcm_and_hides_drafts(self):
        release = asyncio.Event()

        async def stream(*args, **kwargs):
            await release.wait()
            yield b"aa"
            yield b"bb"

        voice = SimpleNamespace(tts_model="voxcpm2", expected_sample_rate=24000, stream_pcm=stream)
        await self.start_session(tts_client=voice, ease_qwen_ending=True)
        await self.handle(dict(type="response.output_text.done", text="취소한 문장"))
        await self.handle(dict(type="response.done", response={"status": "cancelled"}))
        await self.handle(dict(type="response.output_text.done", text="대답이야."))
        await self.handle(dict(type="response.done", response={"status": "completed"}))
        self.ui.studio_event.assert_not_called()
        release.set()
        await eventually(lambda: self.audio.queue_output_audio.call_count == 2)
        self.assertEqual(self.audio.queue_output_audio.call_args_list, [call(b"aa"), call(b"bb")])
        self.ui.studio_event.assert_called_once_with("assistant", "대답이야.")

    async def test_proactive_question_caption_starts_before_completion_receipt(self):
        question = "오늘 한 시까지 보고서 제출했어?"
        self.enterContext(patch("proactive.opener.ReminderOpener.generate_audio", return_value=(question, b"xx")))
        api = SimpleNamespace(claim=AsyncMock(return_value={"delivery_id": 1}), outcome=AsyncMock())
        runtime = SimpleNamespace(validate=AsyncMock(return_value=True), gate=Mock(return_value=None),
                                  text=Mock(return_value="기본 대사"), api=api)
        await self.start_session(proactive=runtime, notification=SimpleNamespace(task={}, settings_version=1))
        self.audio.get_buffered_output_duration.return_value = .05
        await asyncio.wait_for(self._wait_until_queued(), 2)
        self.ui.studio_event.assert_called_once_with("assistant", question)
        self.assertNotIn("proactive_text", self.ui.state)
        self.audio.get_buffered_output_duration.return_value = 0
        await eventually(lambda: "proactive_text" in self.ui.state)
        self.assertEqual(self.ui.state["proactive_text"], question)
        self.ui.studio_event.assert_called_once()

    async def _wait_until_queued(self):
        while not self.audio.queue_output_audio.called:
            await asyncio.sleep(.01)

    async def mic_chunk(self, data, captured=None):
        self.mic.put_nowait(SimpleNamespace(pcm16=data, captured_at=captured or time.time()))
        await eventually(self.mic.empty)

    async def test_reminder_speaks_first_despite_noise_then_accepts_reply(self):
        question = "오늘 보고서 제출했어?"
        preparing, release = asyncio.Event(), asyncio.Event()

        async def stream(*args, **kwargs):
            preparing.set()
            await release.wait()
            yield b"question"

        api = SimpleNamespace(claim=AsyncMock(return_value={"delivery_id": 1}), outcome=AsyncMock())
        runtime = SimpleNamespace(validate=AsyncMock(return_value=True), gate=Mock(return_value=None),
                                  text=Mock(return_value=question), api=api)
        await self.start_session(proactive=runtime, notification=SimpleNamespace(task={}, settings_version=1),
                                 tts_client=SimpleNamespace(stream_pcm=stream), playback_guard_seconds=.08)

        async def noise():
            await self.mic_chunk(b"noise")
            await self.handle(dict(type="input_audio_buffer.speech_started"))
            await self.handle(dict(type="input_audio_buffer.speech_stopped"))
            await self.handle(dict(type="conversation.item.input_audio_transcription.completed", transcript="Mhm."))
            self.client.send_input_audio.assert_not_awaited()
            self.client.create_response.assert_not_awaited()

        await noise()  # The initial delay before even requesting a draft.
        await eventually(lambda: self.client.send_event.called)
        request = self.client.send_event.call_args.args[0]["response"]
        await noise()
        await self.handle(dict(type="response.done", response=dict(id="opener", status="completed",
            metadata=request["metadata"], output=[dict(type="message", content=[dict(type="text", text=question)])])))
        await asyncio.wait_for(preparing.wait(), 2)
        await noise()
        self.audio.get_buffered_output_duration.return_value = .05
        release.set()
        await eventually(lambda: self.audio.queue_output_audio.called)
        captured = time.time()
        await noise()
        self.ui.studio_event.assert_called_once_with("assistant", question)
        self.audio.get_buffered_output_duration.return_value = 0
        await eventually(lambda: "proactive_text" in self.ui.state)
        api.outcome.assert_awaited_with(1, "completed", None)
        await asyncio.sleep(.25)
        await self.mic_chunk(b"old", captured)
        await self.mic_chunk(b"reply")
        self.client.send_input_audio.assert_awaited_once_with(b"reply")
        await self.handle(dict(type="conversation.item.input_audio_transcription.completed", transcript="응"))
        self.client.create_response.assert_awaited_once()
        self.ui.studio_event.assert_called_with("user", "응")

    async def test_withdrawn_reminder_closes_empty_session_without_opening_mic(self):
        runtime = SimpleNamespace(validate=AsyncMock(return_value=False), validation_reason="장면 변경")
        changes = self.enterContext(patch.object(self.ui, "update", wraps=self.ui.update))
        await self.start_session(proactive=runtime, notification=SimpleNamespace(task={}, settings_version=1))
        await eventually(lambda: runtime.validate.called)
        self.mic.put_nowait(SimpleNamespace(pcm16=b"noise", captured_at=time.time()))
        await asyncio.sleep(.2)
        self.assertTrue(self.task.done())
        self.assertEqual(self.task.result()[:2], ("sleep", []))
        self.assertFalse(any(c.kwargs.get("mode") == "listening" for c in changes.call_args_list))
        self.assertIn("장면 변경", self.ui.state["notice"])
        self.client.send_input_audio.assert_not_awaited()
        self.audio.queue_output_audio.assert_not_called()
        self.ui.studio_event.assert_not_called()

    async def test_empty_synthesis_returns_to_standby_without_claim(self):
        async def silent(*args, **kwargs):
            yield b""

        self.enterContext(patch("proactive.opener.ReminderOpener.generate", return_value="제출했어?"))
        api = SimpleNamespace(claim=AsyncMock())
        runtime = SimpleNamespace(validate=AsyncMock(return_value=True), text=Mock(return_value="제출했어?"), api=api)
        await self.start_session(proactive=runtime, notification=SimpleNamespace(task={}, settings_version=1),
                                 tts_client=SimpleNamespace(stream_pcm=silent))
        await eventually(self.task.done)
        self.assertEqual(self.task.result()[:2], ("sleep", []))
        self.assertIn("음성", self.ui.state["notice"])
        api.claim.assert_not_awaited()
        self.audio.queue_output_audio.assert_not_called()

    async def _play_reminder_and_check_caption_after_drain(self, model):
        question = "오늘 자료 다 보냈어?"
        self.enterContext(patch("proactive.opener.ReminderOpener.generate", return_value=question))
        api = SimpleNamespace(claim=AsyncMock(return_value={"delivery_id": 1}), outcome=AsyncMock())
        runtime = SimpleNamespace(validate=AsyncMock(return_value=True), gate=Mock(return_value=None),
                                  text=Mock(return_value=question), api=api)
        t = np.arange(24000) / 24000
        tone = np.rint(10000 * np.sin(2 * np.pi * 170 * t)).astype("<i2").tobytes()

        async def stream(text, **kwargs):
            self.assertEqual(text, question)
            yield tone[:-2]
            yield tone[-2:]

        voice = SimpleNamespace(tts_model=model, expected_sample_rate=24000, stream_pcm=stream)
        await self.start_session(proactive=runtime, notification=SimpleNamespace(task={}, settings_version=1),
                                 tts_client=voice, ease_qwen_ending=True)
        self.audio.get_buffered_output_duration.return_value = .05
        await eventually(lambda: self.audio.queue_output_audio.called)
        self.client.send_event.assert_not_awaited()
        self.audio.queue_output_audio.assert_called_once()
        played = self.audio.queue_output_audio.call_args.args[0]
        self.audio.get_buffered_output_duration.return_value = 0
        await eventually(lambda: "proactive_text" in self.ui.state)
        self.client.send_event.assert_awaited_once_with(dict(type="conversation.item.create", item=dict(
            type="message", role="assistant", content=[dict(type="output_text", text=question)])))
        self.ui.studio_event.assert_called_once_with("assistant", question)
        return tone, played

    async def test_qwen_reminder_eases_ending_before_playing_and_adds_text_after_drain(self):
        tone, played = await self._play_reminder_and_check_caption_after_drain("qwen-1.7b")
        self.assertEqual(played[:24000], tone[:24000])
        self.assertGreater(len(played), len(tone))
        self.assertLessEqual(len(played) - len(tone), 4320)
        self.assertEqual(played[-2:], bytes(2))

    async def test_voxcpm_reminder_plays_all_pcm_without_qwen_effects(self):
        tone, played = await self._play_reminder_and_check_caption_after_drain("voxcpm2")
        self.assertEqual(played, tone)

    async def test_reminder_still_stops_by_gesture_and_listens(self):
        gesture = GestureInput()
        gesture.start, gesture.close = Mock(), Mock()
        self.enterContext(patch("proactive.opener.ReminderOpener.generate_audio", return_value=("제출했어?", b"xx")))
        api = SimpleNamespace(claim=AsyncMock(return_value={"delivery_id": 1}), outcome=AsyncMock())
        runtime = SimpleNamespace(validate=AsyncMock(return_value=True), gate=Mock(return_value=None),
                                  text=Mock(return_value="제출했어?"), api=api)
        await self.start_session(proactive=runtime, notification=SimpleNamespace(task={}, settings_version=1),
                                 gesture_input=gesture, shared_gesture=True, playback_guard_seconds=.08)
        buffered = self.audio.get_buffered_output_duration
        buffered.return_value = .05
        self.audio.clear_output_audio.side_effect = lambda: setattr(buffered, "return_value", 0)
        await eventually(lambda: self.audio.queue_output_audio.called)
        gesture.events.put(time.monotonic())
        await eventually(lambda: api.outcome.await_count == 2)
        self.assertEqual(api.outcome.call_args.args[1], "interrupted")
        self.assertNotIn("proactive_text", self.ui.state)
        await asyncio.sleep(.25)
        await self.mic_chunk(b"after stop")
        self.client.send_input_audio.assert_awaited_once_with(b"after stop")
        self.assertFalse(self.task.done())

    async def test_ordinary_product_stays_private(self):
        self.ui.studio = False
        await self.start_session()
        await self.handle(dict(type="conversation.item.input_audio_transcription.completed", transcript="안녕하세요"))
        await self.handle(dict(type="response.output_audio_transcript.done", transcript="반가워요."))
        self.ui.studio_event.assert_not_called()
