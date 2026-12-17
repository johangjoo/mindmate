from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from console_input import ConsoleInput
from console_session import run_console_session, _TTS_ERROR_NOTICE
from ui_bridge import KioskBridge, wait_for_wake


async def until(predicate, timeout=2):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


class FakeClient:
    def __init__(self):
        self.events = asyncio.Queue()
        self.connect = AsyncMock()
        self.close = AsyncMock()
        self.send_input_audio = AsyncMock()
        self.send_event = AsyncMock()
        self.create_response = AsyncMock()

    async def receive_forever(self, handler):
        while True:
            event = await self.events.get()
            if event is None:
                return
            await handler(event)


class FakeAudio:
    def __init__(self):
        self.start = AsyncMock()
        self.stop = AsyncMock()
        self.ends_at = 0

    def set_status_callback(self, callback):
        pass

    async def read_input_chunk(self):
        await asyncio.Event().wait()

    def queue_output_audio(self, data):
        self.ends_at = time.monotonic() + 0.3
        return 0.3

    def get_buffered_output_duration(self):
        return max(0, self.ends_at - time.monotonic())

    def clear_output_audio(self):
        self.ends_at = 0

    def reset_output_tracking(self):
        pass


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_pir_signal_is_broadcast_and_reconnect_keeps_latest_value(self):
        self.ui.update(mode='idle', gesture='ready')
        async with connect(self.ws_url, origin=self.base) as socket:
            self.assertEqual(json.loads(await socket.recv())['pir'], 'off')
            for level in ('clear', 'motion', 'error', 'clear'):
                self.ui.update(pir=level)
                state = json.loads(await socket.recv())
                self.assertEqual(state['pir'], level)
                self.assertEqual(state['mode'], 'idle')
                self.assertEqual(state['gesture'], 'ready')
        async with connect(self.ws_url, origin=self.base) as socket:
            self.assertEqual(json.loads(await socket.recv())['pir'], 'clear')

    async def test_camera_test_only_idle_and_wake_releases_camera(self):
        self.ui.update(mode='idle')
        wake = asyncio.get_running_loop().create_future()
        async def wait():
            return await wake
        diagnostic = SimpleNamespace(start=Mock(), close=Mock(), display_state=lambda: 'ready')
        waiter = asyncio.create_task(wait_for_wake(SimpleNamespace(wait_for_wake_phrase=wait),
            self.ui, gesture_factory=lambda: diagnostic))
        try:
            async with connect(self.ws_url, origin=self.base) as socket:
                await socket.recv()
                await socket.send(json.dumps(dict(type='set_gesture_test', enabled=True)))
                await until(lambda: self.ui.state['gesture'] == 'ready')
                diagnostic.start.assert_called_once()
                wake.set_result('wake')
                self.assertEqual(await waiter, 'wake')
                diagnostic.close.assert_called_once()
                self.assertFalse(self.ui.state['gesture_test'])
                self.assertEqual(self.ui.state['gesture'], 'off')
            self.ui.update(mode='speaking')
            async with connect(self.ws_url, origin=self.base) as socket:
                await socket.recv()
                await socket.send(json.dumps(dict(type='set_gesture_test', enabled=True)))
                self.assertEqual(json.loads(await socket.recv())['type'], 'error')
                self.assertFalse(self.ui.state['gesture_test'])
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)

    async def asyncSetUp(self):
        self.ui = KioskBridge("cooking")
        await self.ui.start(port=0)
        self.base = f"http://127.0.0.1:{self.ui.port}"
        self.ws_url = f"ws://127.0.0.1:{self.ui.port}/ws"

    async def asyncTearDown(self):
        await self.ui.close()

    async def test_snapshot_commands_validation_and_reconnect(self):
        async with connect(self.ws_url, origin=self.base) as socket:
            self.assertEqual(json.loads(await socket.recv())["character_id"], "cooking")
            for invalid in ('{', '[]', '{"type":"set_character","character_id":"unknown"}'):
                await socket.send(invalid)
                self.assertEqual(json.loads(await socket.recv())["type"], "error")
            self.assertIsNone(self.ui.take_character_request())
            await socket.send(json.dumps({"type": "set_character", "character_id": "study"}))
            pending = json.loads(await socket.recv())
            self.assertEqual(pending["character_id"], "cooking")
            self.assertEqual(pending["pending_character_id"], "study")
            self.assertEqual(self.ui.take_character_request(), "study")
            self.ui.activate_character("study")
            self.ui.update(mode="speaking")
        async with connect(self.ws_url, origin=self.base) as socket:
            state = json.loads(await socket.recv())
            self.assertEqual((state["character_id"], state["mode"]), ("study", "speaking"))
            self.assertIsNone(state["pending_character_id"])
            self.assertIsNone(self.ui.take_character_request())

    async def test_only_ui_files_and_same_origin_are_allowed(self):
        def get(path):
            with urlopen(self.base + path, timeout=2) as response:
                self.assertEqual(response.headers.get("Connection"), "close")
                return response.read()
        self.assertIn(b"Mindmate", await asyncio.to_thread(get, "/"))
        self.assertIn(b"<svg", await asyncio.to_thread(get, "/assets/characters/study/idle.svg"))
        for path in ("/.env", "/../../.env", "/assets/characters/../../../.env", "/tools/gen_placeholder_sprites.py"):
            with self.assertRaises(HTTPError) as error:
                await asyncio.to_thread(get, path)
            self.assertEqual(error.exception.code, 404)
        with self.assertRaises(InvalidStatus) as error:
            async with connect(self.ws_url, origin="https://unrelated.example"):
                pass
        self.assertEqual(error.exception.response.status_code, 403)

    async def test_idle_selection_keeps_same_wakeword_wait(self):
        wake = asyncio.Event()
        async def detect():
            await wake.wait()
            return "진석"
        detector = SimpleNamespace(wait_for_wake_phrase=AsyncMock(side_effect=detect))
        waiter = asyncio.create_task(wait_for_wake(detector, self.ui))
        try:
            async with connect(self.ws_url, origin=self.base) as socket:
                await socket.recv()
                await socket.send(json.dumps({"type": "set_character", "character_id": "study"}))
                await until(lambda: self.ui.character_id == "study")
                self.assertFalse(waiter.done())
                wake.set()
                self.assertEqual(await waiter, "진석")
                detector.wait_for_wake_phrase.assert_awaited_once()
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)

    async def test_rapid_selections_keep_latest_request(self):
        async with connect(self.ws_url, origin=self.base) as socket:
            await socket.recv()
            for character in ("study", "cooking", "study"):
                await socket.send(json.dumps({"type": "set_character", "character_id": character}))
                await socket.recv()
            self.assertEqual(self.ui.take_character_request(), "study")
            self.assertIsNone(self.ui.take_character_request())


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ui = KioskBridge()
        self.client = FakeClient()
        self.audio = FakeAudio()
        self.commands = patch("console_session.poll_console_command", return_value=None)
        self.commands.start()
        self.task = None

    async def asyncTearDown(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.commands.stop()

    async def start_session(self, tts=None):
        self.task = asyncio.create_task(run_console_session(
            self.client, self.audio, 10, False, ui=self.ui, tts_client=tts,
        ))
        await until(lambda: self.ui.state["mode"] == "listening")

    async def test_realtime_speaking_lasts_until_audio_buffer_drains(self):
        await self.start_session()
        await self.client.events.put({"type": "input_audio_buffer.speech_stopped"})
        await until(lambda: self.ui.state["mode"] == "thinking")
        await self.client.events.put({"type": "response.output_audio.delta", "delta": base64.b64encode(b"\0\0" * 10).decode()})
        await until(lambda: self.ui.state["mode"] == "speaking")
        await self.client.events.put({"type": "response.done"})
        await asyncio.sleep(0.05)
        self.assertEqual(self.ui.state["mode"], "speaking")
        await until(lambda: self.ui.state["mode"] == "listening")

    async def test_cosyvoice_playback_has_same_display_states(self):
        async def stream(text, character_id):
            await asyncio.sleep(0.05)
            yield b"\0\0" * 10
        await self.start_session(SimpleNamespace(stream_pcm=stream))
        self.ui.update(notice=_TTS_ERROR_NOTICE)
        await self.client.events.put({"type": "response.created"})
        await self.client.events.put({"type": "response.output_text.done", "text": "안녕하세요"})
        await self.client.events.put({"type": "response.done"})
        await until(lambda: self.ui.state["mode"] == "thinking")
        await until(lambda: self.ui.state["mode"] == "speaking")
        self.assertEqual(self.ui.state["notice"], "")
        await until(lambda: self.ui.state["mode"] == "listening")

    async def test_touch_switch_stops_audio_and_does_not_replay_private_text(self):
        await self.start_session()
        await self.client.events.put({"type": "conversation.item.input_audio_transcription.completed", "transcript": "공부 기록입니다"})
        await until(lambda: self.client.create_response.await_count == 1)
        self.audio.queue_output_audio(b"123")
        self.ui._requested_character = "cooking"
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result[0], "switch")
        self.assertEqual(result[1], [{"role": "user", "text": "공부 기록입니다"}])
        self.assertEqual(result[2:], ("cooking", ""))
        self.assertEqual(self.audio.get_buffered_output_duration(), 0)
        self.client.close.assert_awaited_once()
        self.audio.stop.assert_awaited_once()

    async def test_long_tts_answer_plays_all_chunks_in_order(self):
        calls = []
        text = "재료를 손질하고 천천히 볶아. " * 30 + "마지막에는 꼭 불을 꺼줘."
        async def stream(part, character_id):
            calls.append((part, character_id))
            await asyncio.sleep(0.01)
            yield b"\0\0" * 10
        await self.start_session(SimpleNamespace(stream_pcm=stream))
        await self.client.events.put({"type": "response.output_text.done", "text": text})
        await self.client.events.put({"type": "response.done", "response": {"output": []}})
        await until(lambda: bool(calls) and calls[-1][0].endswith("마지막에는 꼭 불을 꺼줘"))
        self.assertGreater(len(calls), 1)
        self.assertEqual(" ".join(part for part, _ in calls), text.rstrip("."))
        self.assertTrue(all(len(part) <= 180 and character == "study" for part, character in calls))

    async def test_tool_preamble_is_not_spoken_or_saved(self):
        calls = []
        async def stream(text, character_id):
            calls.append(text)
            yield b"\0\0" * 10
        await self.start_session(SimpleNamespace(stream_pcm=stream))
        with patch("console_session.local_tools.execute", return_value={"ok": True}):
            await self.client.events.put({"type": "response.created"})
            await self.client.events.put({
                "type": "response.output_text.done",
                "text": "이번 주 할 일을 찾아볼게. 잠깐만.",
            })
            await self.client.events.put({
                "type": "response.done",
                "response": {"output": [{
                    "type": "function_call", "name": "list_tasks",
                    "call_id": "call-1", "arguments": "{}",
                }]},
            })
            await until(lambda: self.client.create_response.await_count == 1)
        self.assertEqual(calls, [])

        await self.client.events.put({"type": "response.created"})
        await self.client.events.put({
            "type": "response.output_text.done",
            "text": "내일 캡스톤 발표 준비가 가장 급해.",
        })
        await self.client.events.put({"type": "response.done", "response": {"output": []}})
        await until(lambda: calls == ["내일 캡스톤 발표 준비가 가장 급해"])
        await self.client.events.put(None)
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result[1], [
            {"role": "assistant", "text": "내일 캡스톤 발표 준비가 가장 급해."}
        ])

    async def test_disconnection_returns_transcript_for_saving(self):
        await self.start_session()
        await self.client.events.put({"type": "conversation.item.input_audio_transcription.completed", "transcript": "기억해 주세요"})
        await self.client.events.put(None)
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result[0], "error")
        self.assertEqual(result[1][0]["text"], "기억해 주세요")

    async def test_headless_stdin_does_not_end_session(self):
        self.commands.stop()
        with patch("sys.stdin", io.StringIO("")), patch("builtins.input") as keyboard:
            reader = ConsoleInput()
            with patch("console_session.poll_console_command", side_effect=reader.poll):
                await self.start_session()
                await asyncio.sleep(0.15)
                self.assertFalse(self.task.done())
                keyboard.assert_not_called()
                await self.client.events.put(None)
                self.assertEqual((await self.task)[0], "error")

    async def test_connect_failure_closes_audio_and_socket(self):
        self.client.connect.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            await run_console_session(self.client, self.audio, 10, False, ui=self.ui)
        self.audio.stop.assert_awaited_once()
        self.client.close.assert_awaited_once()

    async def test_replay_send_failure_cleans_up_background_tasks(self):
        self.client.send_event.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            await run_console_session(self.client, self.audio, 10, False, ui=self.ui, initial_text="hello")
        self.audio.stop.assert_awaited_once()
        self.client.close.assert_awaited_once()


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_touch_switch_saves_old_character_then_loads_new_pack(self):
        import main as runtime
        from dataclasses import replace
        from config import load_config
        with patch.dict("os.environ", {
            "OPENAI_API_KEY": "offline-test", "MINDMATE_PROFILE": "pi",
            "MINDMATE_OUTPUT_MODE": "realtime_audio", "MINDMATE_SERVER_URL": "http://offline.test",
            "MINDMATE_USER_ID": "offline-test", "MINDMATE_API_KEY": "test-key",
        }):
            config = load_config()
        # Keep exercising the legacy PC character path. Pi now uses shared
        # memory and fixed external Qwen output instead of character switching.
        config = replace(config, profile_name="pc", output_mode="realtime_audio")
        calls = []
        class Memory:
            enabled = True
            def __init__(self, **kwargs):
                self.character = kwargs["character_id"]
            async def verify(self):
                return True
            async def get_memory_pack(self):
                calls.append(("pack", self.character))
                return None
            async def save_session(self, transcript, extract):
                calls.append(("save", self.character, transcript))
                return {"session_id": "offline-session", "memory_queue": {"enqueued": True},
                        "extract_result": {"status": "waiting", "pending_count": 1}}
        sessions = []
        async def session(*args, **kwargs):
            sessions.append((kwargs["character_id"], kwargs["initial_text"]))
            if len(sessions) == 1:
                return "switch", [{"role": "user", "text": "private study"}], "cooking", ""
            return "exit", [], None, None
        detector = SimpleNamespace(wait_for_wake_phrase=AsyncMock(return_value="진석"), close=lambda: None)
        with patch.object(runtime, "MemoryServerClient", Memory), \
             patch.object(runtime, "create_wakeword_detector", return_value=detector), \
             patch.object(runtime, "SoundDeviceAudioIO", return_value=FakeAudio()), \
             patch.object(runtime, "RealtimeClient"), \
             patch.object(runtime, "write_realtime_prompt_log", return_value=None), \
             patch.object(runtime, "run_console_session", side_effect=session):
            await runtime._run(config, KioskBridge())
        self.assertEqual(sessions, [("study", None), ("cooking", "")])
        self.assertEqual(calls[0], ("pack", "study"))
        self.assertEqual(calls[1][:2], ("save", "study"))
        self.assertEqual(calls[2], ("pack", "cooking"))
        detector.wait_for_wake_phrase.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
