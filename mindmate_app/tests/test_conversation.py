"""No hardware, network, account secrets or paid model calls in this suite."""
import asyncio
import sys
import threading
import types
import unittest
from unittest.mock import AsyncMock
from unittest.mock import patch

from mindmate_app.conversation import Conversation, _ProductionBackend, _save_status


class UI:
    def __init__(self, saving=True):
        self.state = {"memory_enabled": saving, "mode": "idle"}
        self.character_id = "study"
        self.languages = None
        self.history = []

    def update(self, **values):
        self.state.update(values)
        self.history.append(values)


class Memory:
    enabled = True

    def __init__(self):
        self.verified = self.loaded = 0
        self.verify_ok = True
        self.context = {"text": "account scoped memory"}
        self.saved = []
        self.save_error = None
        self.ack = {"session_id": "ack", "memory_queue": {"enqueued": True},
                    "extract_result": {"status": "waiting", "pending_count": 1}}
        self.load_block = None

    async def verify(self):
        self.verified += 1
        return self.verify_ok

    async def get_memory_pack(self):
        self.loaded += 1
        if self.load_block is not None:
            await self.load_block.wait()
        return self.context

    async def save_session(self, transcript, **kwargs):
        self.saved.append((transcript, kwargs))
        if self.save_error:
            raise self.save_error
        return self.ack


class TTS:
    tts_model = "qwen-1.7b"

    def __init__(self):
        self.selected = self.verified = 0
        self.fail = False
        self.voice = None

    async def with_account_voice(self):
        self.selected += 1
        if self.fail:
            raise RuntimeError("private URL and key must never be shown")
        return self.voice or self

    async def verify(self):
        self.verified += 1


class Wake:
    def __init__(self):
        self.active = False
        self.event = asyncio.Event()
        self.fail = False
        self.closed = 0
        self.phrases = ()
        self.monitor = None
        self.listens = 0

    def set_monitor(self, callback):
        self.monitor = callback

    def set_wake_phrases(self, values):
        self.phrases = values

    async def wait_for_wake_phrase(self):
        self.active = True
        self.listens += 1
        try:
            if self.fail:
                raise OSError("private device path")
            while True:
                await self.event.wait()
                self.event.clear()
                if self.monitor is None:
                    return "wake"
                self.monitor(-22.0, "wake", "wake", True, 0)
        finally:
            self.active = False

    def close(self):
        self.closed += 1


class Backend:
    def __init__(self):
        self.mem = Memory()
        self.voice = TTS()
        self.detector = Wake()
        self.wake_calls = 0
        self.streams = []
        self.sessions = []
        self.tool_settings = []
        self.block = False
        self.session_error = False
        self.transcript = [{"role": "user", "text": "test"}]
        self.loading_wake = self.release_wake = None

    def memory(self, config, character):
        return self.mem

    def tts(self, config):
        return self.voice

    def wake(self, config):
        self.wake_calls += 1
        if self.loading_wake is not None:
            self.loading_wake.set()
            self.release_wake.wait(2)
        return self.detector

    def audio(self, config):
        assert not self.detector.active, "wake input still open"
        stream = types.SimpleNamespace(start_input=AsyncMock(), stop=AsyncMock())
        self.streams.append(stream)
        return stream

    def instructions(self, config, context, use_tts):
        return "instructions", "location"

    def default_language(self, instructions):
        return instructions + " ko"

    def prepare_tools(self, config, character, location):
        self.tool_settings.append((config.memory_user_id, character, location))

    async def session(self, config, **kwargs):
        assert not self.detector.active, "two microphone owners"
        self.sessions.append(kwargs)
        kwargs["ui"].update(mode="listening")
        if self.session_error:
            raise RuntimeError("private URL and key must never be shown")
        if self.block:
            assert await kwargs["control"].get() == "sleep"
        return "sleep", self.transcript, None, None


async def eventually(predicate):
    for _ in range(1000):
        if predicate():
            return
        await asyncio.sleep(.001)
    raise AssertionError("state transition timed out")


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.controllers = []
        self.config = types.SimpleNamespace(
            output_mode="cosyvoice_tts", memory_user_id="demo", memory_server_url="https://unused.invalid",
            memory_api_key="never-output", api_key="never-output", model="test-realtime",
            transcribe_model="test-transcribe", reasoning_effort="low",
            tts_barge_in_enabled=False, tts_max_chars=180,
            profile=types.SimpleNamespace(voice="default", instructions="fallback", aec_enabled=False,
                                          barge_in_enabled=False, vad_threshold=.5,
                                          vad_prefix_padding_ms=300, vad_silence_duration_ms=600,
                                          sample_rate=24000, chunk_ms=20, input_device="default",
                                          output_device="default", awake_idle_seconds=999))

    async def asyncTearDown(self):
        for engine, task in self.controllers:
            await engine.close()
            await task

    async def engine(self, *, saving=True, backend=None, ui=None):
        ui = ui or UI(saving)
        backend = backend or Backend()
        engine = Conversation(self.config, ui, object(), backend=backend)
        task = asyncio.create_task(engine.run())
        self.controllers.append((engine, task))
        await eventually(lambda: backend.voice.selected > 0 and "account_ready" in ui.state)
        return engine, ui, backend

    def mock_wake_console(self, *, fail=False):
        window_closed = asyncio.Event()
        observed = asyncio.Event()

        async def run(detector, label):
            detector.set_monitor(lambda *_event: observed.set())
            try:
                await window_closed.wait()
                if fail:
                    raise OSError("private console path")
            finally:
                detector.set_monitor(None)

        console = AsyncMock(side_effect=run)
        self.enterContext(patch("mindmate_app.conversation.run_wake_console", console))
        return console, window_closed, observed

    async def test_mobile_name_updates_live_listener_without_reopening_devices(self):
        self.config.profile.wake_phrases = ("마인드메이트야", "마인드매이트야")
        backend = Backend()
        backend.wake_profile = AsyncMock(return_value=("마인드 메이트", ()))
        engine, ui, _ = await self.engine(backend=backend)
        await eventually(lambda: ui.state["wake_label"] == "마인드 메이트야")
        self.assertEqual(backend.wake_calls, 0)
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        self.assertIn("마인드매이트야", backend.detector.phrases)
        backend.wake_profile.return_value = ("하루", ())
        await engine._refresh_wake_name()
        self.assertEqual(backend.detector.phrases, ("하루야", "하루"))
        self.assertEqual(ui.state["wake_label"], "하루야")
        self.assertEqual(backend.wake_calls, 1)
        self.assertTrue(backend.detector.active)
        self.assertEqual(backend.mem.loaded, 0)
        backend.wake_profile.return_value = ("별빛", ("별비차", "별비기"))
        await engine._refresh_wake_name()
        self.assertIn("별비차", backend.detector.phrases)
        self.assertIn("별비기", backend.detector.phrases)
        self.assertNotIn("하루야", backend.detector.phrases)

    async def test_pending_then_ready_updates_once_and_does_not_carry_aliases_across_names(self):
        backend = Backend()
        backend.wake_profile = AsyncMock(return_value=("포포", ()))
        engine, ui, _ = await self.engine(backend=backend)
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        self.assertEqual(backend.detector.phrases, ("포포야", "포포"))
        backend.wake_profile.return_value = ("포포", ("뽀포야",))
        with patch.object(backend.detector, "set_wake_phrases",
                          wraps=backend.detector.set_wake_phrases) as update:
            await engine._refresh_wake_name()
            await engine._refresh_wake_name()
            update.assert_called_once_with(("포포야", "포포", "뽀포야"))
            backend.wake_profile.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                await engine._refresh_wake_name()
            self.assertEqual(backend.detector.phrases, ("포포야", "포포", "뽀포야"))
        backend.wake_profile.side_effect = None
        backend.wake_profile.return_value = ("하늘", ())
        await engine._refresh_wake_name()
        self.assertEqual(backend.detector.phrases, ("하늘아", "하늘"))
        self.assertEqual(ui.state["wake_label"], "하늘아")
        self.assertEqual(backend.wake_calls, 1)

    async def test_name_change_during_model_initialization_and_session(self):
        backend = Backend()
        backend.loading_wake = threading.Event()
        backend.release_wake = threading.Event()
        backend.wake_profile = AsyncMock(return_value=("별이", ()))
        backend.block = True
        engine, ui, _ = await self.engine(backend=backend)
        engine.set_wake(True)
        await eventually(backend.loading_wake.is_set)
        backend.wake_profile.return_value = ("도담", ())
        await engine._refresh_wake_name()
        backend.release_wake.set()
        await eventually(lambda: backend.detector.active)
        self.assertEqual(backend.detector.phrases[0], "도담아")
        engine.start()
        await eventually(lambda: ui.state["mode"] == "listening")
        backend.wake_profile.return_value = ("모모", ())
        await engine._refresh_wake_name()
        self.assertEqual(ui.state["wake_label"], "도담아")
        engine.end()
        await eventually(lambda: backend.detector.active)
        await engine._refresh_wake_name()
        self.assertEqual(ui.state["wake_label"], "모모야")
        self.assertEqual(backend.wake_calls, 1)

    async def test_studio_and_product_use_account_voice_despite_obsolete_comparison_flag(self):
        from src.tts_client import CosyVoiceTTSClient
        ui, backend = UI(), Backend()
        backend.voice = CosyVoiceTTSClient(
            "https://unused.invalid/users/demo/inference/tts", api_key="test",
            tts_model="qwen-1.7b")
        engine = Conversation(self.config, ui, object(), backend=backend)
        saved = dict(mode="custom", tts_model="voxcpm2", voice_id="a"*32, revision=3)
        health = dict(status="ready", loaded_model="qwen-1.7b", sample_rate=24000)
        with patch.object(CosyVoiceTTSClient, "_read_json", side_effect=[
                dict(selection=saved, preference=saved), health,
                dict(selection=saved, preference=saved), health,
                dict(selection=None, preference=dict(mode="realtime", voice="cedar"),
                     realtime_voices=["cedar"])]) as read, \
                patch.dict("os.environ", MINDMATE_STUDIO_COSYVOICE="1"):
            for ui.studio in (False, True):
                _, selected = await engine._select_output()
                self.assertEqual(selected.tts_model, "qwen-1.7b")
                self.assertEqual(selected._voice_parameters(), dict(
                    custom_voice_id="a"*32, custom_voice_revision=3))
                self.assertEqual(ui.state["tts_model"], "qwen-1.7b")
                self.assertIn("tts_model=qwen-1.7b", read.call_args.args[0])
            self.assertEqual(await engine._select_output(), ("cedar", None))
            self.assertEqual(read.call_count, 5)

    async def test_startup_only_checks_auth_and_voice_no_devices_or_memory_pack(self):
        engine, ui, backend = await self.engine()
        await asyncio.sleep(.01)
        self.assertFalse(engine.active)
        self.assertEqual(backend.mem.verified, 1)
        self.assertEqual(backend.mem.loaded, 0)
        self.assertEqual(backend.wake_calls, 0)
        self.assertEqual(backend.streams, [])
        self.assertEqual(backend.sessions, [])
        self.assertTrue(ui.state["account_ready"])
        self.assertEqual(ui.state["wake_status"], "off")
        self.assertEqual(ui.state["tts_model"], "qwen-1.7b")

    async def test_single_manual_session_end_and_language_and_memory_snapshot(self):
        engine, ui, backend = await self.engine()
        backend.block = True
        language = types.SimpleNamespace(instructions="account language", finished=0)

        def finish():
            language.finished += 1

        language.finish = finish

        async def begin(instructions):
            self.assertEqual(instructions, "instructions")
            return language

        ui.languages = types.SimpleNamespace(begin=begin)
        self.assertTrue(engine.start())
        self.assertFalse(engine.start())
        await eventually(lambda: len(backend.sessions) == 1)
        ui.state["memory_enabled"] = False
        engine.end()
        await eventually(lambda: not engine.active)
        self.assertEqual(backend.sessions[0]["instructions"], "account language")
        self.assertIs(backend.sessions[0]["camera"], engine.camera)
        self.assertEqual(language.finished, 1)
        self.assertEqual(backend.mem.saved[0][1], {"extract": True})
        self.assertEqual(backend.tool_settings, [("demo", "study", "location")])
        self.assertEqual(ui.state["memory_status"], "waiting")
        self.assertEqual(ui.state["memory_pending_count"], 1)
        self.assertEqual(backend.voice.selected, 2)  # Settings read again at start.

    async def test_memory_off_still_loads_context_without_saving(self):
        engine, ui, backend = await self.engine(saving=False)
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(backend.mem.loaded, 1)
        self.assertEqual(backend.mem.saved, [])
        self.assertEqual(ui.state["memory_status"], "disabled")

    async def test_tts_failure_then_manual_retry_without_error_detail_leak(self):
        backend = Backend()
        backend.voice.fail = True
        engine, ui, backend = await self.engine(backend=backend)
        engine.start()
        await eventually(lambda: backend.voice.selected == 2 and not engine.active)
        self.assertEqual(backend.sessions, [])
        backend.streams[0].start_input.assert_awaited_once()
        backend.streams[0].stop.assert_awaited_once()
        self.assertNotIn("private", repr(ui.history))
        backend.voice.fail = False
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(ui.state["tts_status"], "서버 연결됨")
        self.assertIs(backend.sessions[0]["audio"], backend.streams[1])

    async def test_empty_memory_closes_buffer_without_upload_and_retries_later(self):
        engine, ui, backend = await self.engine()
        backend.mem.context = {"text": " "}
        engine.start()
        await eventually(lambda: backend.mem.loaded == 1 and not engine.active)
        self.assertEqual(backend.sessions, [])
        backend.streams[0].stop.assert_awaited_once()
        self.assertFalse(ui.state["account_ready"])
        backend.mem.context = {"text": "restored"}
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertTrue(ui.state["account_ready"])

    async def test_selected_realtime_voice_does_not_start_external_tts(self):
        backend = Backend()
        backend.voice.voice = "selected-default"
        engine, ui, backend = await self.engine(backend=backend)
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertIsNone(backend.sessions[0]["tts"])
        self.assertEqual(backend.sessions[0]["voice"], "selected-default")
        self.assertEqual(backend.voice.verified, 0)

    async def test_session_exception_recovers_and_does_not_display_error_details(self):
        engine, ui, backend = await self.engine()
        backend.session_error = True
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(ui.state["mode"], "idle")
        self.assertNotIn("private", repr(ui.history))
        backend.session_error = False
        engine.start()
        await eventually(lambda: len(backend.sessions) == 2 and not engine.active)
        self.assertEqual(len(backend.mem.saved), 1)

    async def test_end_cancels_memory_setup_and_discards_early_input(self):
        engine, ui, backend = await self.engine()
        backend.mem.load_block = asyncio.Event()
        engine.start()
        await eventually(lambda: backend.mem.loaded == 1)
        self.assertEqual(ui.state["mode"], "connecting")
        backend.streams[0].start_input.assert_awaited_once()
        backend.streams[0].stop.assert_not_awaited()
        engine.end()
        await eventually(lambda: not engine.active)
        self.assertEqual(backend.sessions, [])
        backend.streams[0].stop.assert_awaited_once()
        self.assertEqual(ui.state["mode"], "idle")

    async def test_manual_input_starts_before_voice_request_and_is_reused(self):
        engine, ui, backend = await self.engine()
        pending = asyncio.Event()

        async def voice():
            await pending.wait()
            return backend.voice

        backend.voice.with_account_voice = AsyncMock(side_effect=voice)
        engine.start()
        await eventually(lambda: backend.voice.with_account_voice.await_count == 1)
        backend.streams[0].start_input.assert_awaited_once()
        self.assertEqual(ui.state["mode"], "connecting")
        self.assertEqual(backend.sessions, [])
        pending.set()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(len(backend.streams), 1)
        self.assertIs(backend.sessions[0]["audio"], backend.streams[0])
        backend.streams[0].stop.assert_awaited_once()

    async def test_input_start_failure_is_cleaned_up_before_retry(self):
        engine, ui, backend = await self.engine()
        stream = types.SimpleNamespace(start_input=AsyncMock(side_effect=OSError("private device path")),
                                       stop=AsyncMock())
        with patch.object(backend, "audio", return_value=stream):
            engine.start()
            await eventually(lambda: stream.stop.await_count == 1 and not engine.active)
        self.assertEqual(backend.mem.loaded, 0)
        self.assertEqual(backend.sessions, [])
        self.assertNotIn("private", repr(ui.history))
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertIsNot(backend.sessions[0]["audio"], stream)

    async def test_bad_save_ack_never_claims_success(self):
        engine, ui, backend = await self.engine()
        backend.mem.ack = {"session_id": "ack"}
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(ui.state["memory_status"], "error")

    async def test_acknowledged_raw_save_failure_is_not_reuploaded(self):
        engine, ui, backend = await self.engine()
        error = RuntimeError("private processing response")
        error.raw_saved = True
        backend.mem.save_error = error
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(len(backend.mem.saved), 1)
        self.assertEqual(ui.state["memory_status"], "raw_saved")
        self.assertNotIn("private", repr(ui.history))

    async def test_wake_manual_handoff_closes_listener_before_session_then_resumes(self):
        engine, ui, backend = await self.engine()
        backend.block = True
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        self.assertTrue(engine.start())
        await eventually(lambda: backend.sessions)
        self.assertFalse(backend.detector.active)
        engine.end()
        await eventually(lambda: backend.detector.active)
        self.assertEqual(len(backend.sessions), 1)
        engine.set_wake(False)
        await eventually(lambda: not backend.detector.active)
        self.assertFalse(ui.state["wake_enabled"])

    async def test_wake_detection_starts_one_normal_session(self):
        engine, ui, backend = await self.engine()
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        backend.detector.event.set()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertIsNone(backend.sessions[0]["notification"])
        backend.streams[0].start_input.assert_awaited_once()
        self.assertIs(backend.sessions[0]["audio"], backend.streams[0])
        await eventually(lambda: backend.detector.active)
        self.assertEqual(len(backend.sessions), 1)

    async def test_wake_check_requires_a_ready_listener_and_no_session(self):
        console, _, _ = self.mock_wake_console()
        engine, ui, backend = await self.engine()
        self.assertIs(ui.state["wake_testing"], False)
        with self.assertRaises(ValueError):
            await engine.set_wake_check(True)
        backend.loading_wake, backend.release_wake = threading.Event(), threading.Event()
        engine.set_wake(True)
        try:
            await eventually(backend.loading_wake.is_set)
            with self.assertRaises(ValueError):
                await engine.set_wake_check(True)
        finally:
            backend.release_wake.set()
        await eventually(lambda: backend.detector.active)
        backend.block = True
        self.assertTrue(engine.start())
        await eventually(lambda: backend.sessions)
        with self.assertRaises(ValueError):
            await engine.set_wake_check(True)
        console.assert_not_awaited()
        self.assertIs(ui.state["wake_testing"], False)
        self.assertIsNone(backend.detector.monitor)

    async def test_wake_check_reuses_listener_and_window_exit_restores_normal_calls(self):
        console, window_closed, observed = self.mock_wake_console()
        engine, ui, backend = await self.engine()
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        await engine.set_wake_check(True)
        await eventually(lambda: backend.detector.monitor is not None)
        await engine.set_wake_check(True)
        self.assertIs(ui.state["wake_testing"], True)
        self.assertFalse(engine.start())
        self.assertFalse(engine.start(proactive=object(), notification={"id": "scheduled"}))
        backend.detector.event.set()
        await eventually(observed.is_set)
        console.assert_awaited_once()
        detector, label = console.await_args.args
        self.assertIs(detector, backend.detector)
        self.assertEqual(label(), ui.state["wake_label"])
        backend.wake_profile = AsyncMock(return_value=("하루", ()))
        await engine._refresh_wake_name()
        self.assertEqual(label(), "하루야")
        self.assertEqual(backend.sessions, [])
        self.assertEqual(backend.mem.loaded, 0)
        self.assertEqual(backend.streams, [])
        window_closed.set()
        await eventually(lambda: not ui.state["wake_testing"] and backend.detector.monitor is None)
        self.assertTrue(backend.detector.active)
        self.assertEqual(backend.detector.listens, 1)
        self.assertEqual(backend.wake_calls, 1)
        self.assertEqual(ui.state["wake_status"], "ready")
        backend.detector.event.set()
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertEqual(len(backend.sessions), 1)
        self.assertEqual(len(backend.streams), 1)

    async def test_wake_check_explicit_close_and_disabling_listener_both_detach_monitor(self):
        console, _, _ = self.mock_wake_console()
        engine, ui, backend = await self.engine()
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        await engine.set_wake_check(True)
        await eventually(lambda: backend.detector.monitor is not None)
        await engine.set_wake_check(False)
        await engine.set_wake_check(False)
        self.assertIsNone(backend.detector.monitor)
        self.assertIs(ui.state["wake_testing"], False)
        self.assertTrue(backend.detector.active)
        await engine.set_wake_check(True)
        await eventually(lambda: backend.detector.monitor is not None)
        engine.set_wake(False)
        await eventually(lambda: not backend.detector.active and backend.detector.monitor is None
                         and not ui.state["wake_testing"])
        self.assertFalse(ui.state["wake_enabled"])
        self.assertEqual(console.await_count, 2)
        self.assertEqual(backend.streams, [])
        self.assertEqual(backend.sessions, [])

    async def test_app_close_cancels_wake_check_and_releases_detector(self):
        self.mock_wake_console()
        engine, ui, backend = await self.engine()
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        await engine.set_wake_check(True)
        await eventually(lambda: backend.detector.monitor is not None)
        await engine.close()
        self.assertIs(ui.state["wake_testing"], False)
        self.assertIsNone(backend.detector.monitor)
        self.assertFalse(backend.detector.active)
        self.assertEqual(backend.detector.closed, 1)
        self.assertEqual(backend.streams, [])

    async def test_wake_console_error_recovers_without_exposing_device_details(self):
        _, window_closed, _ = self.mock_wake_console(fail=True)
        engine, ui, backend = await self.engine()
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        await engine.set_wake_check(True)
        await eventually(lambda: backend.detector.monitor is not None)
        window_closed.set()
        await eventually(lambda: not ui.state["wake_testing"] and backend.detector.monitor is None)
        self.assertNotIn("private", repr(ui.history))
        self.assertTrue(backend.detector.active)
        self.assertEqual(ui.state["wake_status"], "ready")
        self.assertEqual(backend.detector.listens, 1)
        self.assertTrue(engine.start())
        await eventually(lambda: backend.sessions and not engine.active)

    async def test_wake_error_leaves_manual_available_and_toggle_retries(self):
        engine, ui, backend = await self.engine()
        backend.detector.fail = True
        engine.set_wake(True)
        await eventually(lambda: ui.state["wake_status"] == "error")
        self.assertEqual(backend.wake_calls, 1)
        engine.start()
        await eventually(lambda: backend.sessions and not engine.active)
        backend.detector.fail = False
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        self.assertEqual(backend.wake_calls, 2)

    async def test_disable_during_model_load_closes_late_detector_without_listening(self):
        backend = Backend()
        backend.loading_wake, backend.release_wake = threading.Event(), threading.Event()
        engine, ui, backend = await self.engine(backend=backend)
        engine.set_wake(True)
        await eventually(backend.loading_wake.is_set)
        engine.set_wake(False)
        await asyncio.sleep(.01)
        backend.release_wake.set()
        await eventually(lambda: backend.detector.closed == 1)
        self.assertFalse(backend.detector.active)
        self.assertEqual(backend.sessions, [])

    async def test_proactive_offer_passed_without_modification(self):
        engine, ui, backend = await self.engine()
        proactive, notification = object(), {"id": "scheduled"}
        self.assertTrue(engine.start(proactive=proactive, notification=notification))
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertIs(backend.sessions[0]["proactive"], proactive)
        self.assertIs(backend.sessions[0]["notification"], notification)
        self.assertIsNone(backend.sessions[0]["audio"])
        self.assertEqual(backend.streams, [])

    async def test_wake_wins_over_simultaneous_automatic_offer(self):
        engine, ui, backend = await self.engine()
        engine.set_wake(True)
        await eventually(lambda: backend.detector.active)
        backend.detector.event.set()
        self.assertTrue(engine.start(proactive=object(), notification={"id": "scheduled"}))
        await eventually(lambda: backend.sessions and not engine.active)
        self.assertIsNone(backend.sessions[0]["notification"])

    async def test_close_stops_session_and_rejects_future_starts(self):
        engine, ui, backend = await self.engine()
        backend.block = True
        engine.start()
        await eventually(lambda: backend.sessions)
        await engine.close()
        self.assertFalse(engine.start())
        self.assertFalse(ui.state["wake_enabled"])
        self.assertEqual(ui.state["mode"], "idle")

    async def test_production_adapter_uses_shared_camera_language_and_30_second_idle(self):
        calls = {}

        def options(**kwargs):
            calls["options"] = kwargs
            return kwargs

        def audio(**kwargs):
            calls["audio"] = kwargs
            return "audio"

        async def run(client, io, **kwargs):
            calls["session"] = kwargs
            calls["session_audio"] = io
            return "sleep", [], None, None

        modules = {
            "audio.sounddevice_io": types.SimpleNamespace(SoundDeviceAudioIO=audio),
            "console_session": types.SimpleNamespace(run_console_session=run),
            "realtime_client": types.SimpleNamespace(RealtimeClient=lambda value: value,
                                                      RealtimeClientOptions=options),
            "reply_language": types.SimpleNamespace(TOOL={"name": "language"}),
            "tools": types.SimpleNamespace(TOOL_DEFINITIONS=[{"name": "memory"}, {"name": "search_web"}]),
        }
        camera, language, proactive, notification = object(), object(), object(), object()
        with patch.dict(sys.modules, modules):
            await _ProductionBackend().session(
                self.config, instructions="selected language", voice="voice", tts=object(),
                memory=object(), ui=UI(), camera=camera, control=asyncio.Queue(),
                language_session=language, character="study", proactive=proactive,
                notification=notification)
        self.assertEqual(calls["session"]["idle_timeout_seconds"], 30)
        self.assertEqual(calls["session"]["playback_guard_seconds"], 0.08)
        self.assertTrue(calls["session"]["shared_gesture"])
        self.assertIs(calls["session"]["gesture_input"], camera)
        self.assertIs(calls["session"]["language_session"], language)
        self.assertIs(calls["session"]["notification"], notification)
        self.assertEqual(calls["options"]["output_modality"], "text")
        self.assertEqual(calls["options"]["reasoning_effort"], "low")
        self.assertEqual([t["name"] for t in calls["options"]["tools"]], ["memory", "search_web", "language"])
        self.assertEqual(calls["options"]["vad_prefix_padding_ms"], 500)
        self.assertEqual(calls["options"]["vad_threshold"], self.config.profile.vad_threshold)
        self.assertEqual(calls["options"]["vad_silence_duration_ms"], self.config.profile.vad_silence_duration_ms)
        self.assertEqual(calls["session_audio"], "audio")

        calls.clear()
        self.config.profile.vad_prefix_padding_ms = 650
        opened = object()
        with patch.dict(sys.modules, modules):
            await _ProductionBackend().session(
                self.config, instructions="selected language", voice="voice", tts=object(),
                memory=object(), ui=UI(), camera=camera, control=asyncio.Queue(),
                language_session=language, character="study", audio=opened)
        self.assertEqual(calls["options"]["vad_prefix_padding_ms"], 650)
        self.assertIs(calls["session_audio"], opened)
        self.assertNotIn("audio", calls)
        studio = UI()
        studio.studio = True
        with patch.dict(sys.modules, modules):
            await _ProductionBackend().session(
                self.config, instructions="test", voice="voice", tts=object(),
                memory=object(), ui=studio, camera=camera, control=asyncio.Queue(),
                language_session=language, character="study", audio=opened)
        self.assertEqual(calls["options"]["reasoning_effort"], "low")
        self.assertIn("search_web", [t["name"] for t in calls["options"]["tools"]])
        self.assertEqual(self.config.reasoning_effort, "low")

    def test_save_status_busy_is_distinct_and_invalid_count_rejected(self):
        ack = {"session_id": "ack", "memory_queue": {"enqueued": True},
               "extract_result": {"status": "busy", "pending_count": 5}}
        self.assertEqual(_save_status(ack), ("busy", 5))
        ack["extract_result"]["pending_count"] = True
        with self.assertRaises(ValueError):
            _save_status(ack)
