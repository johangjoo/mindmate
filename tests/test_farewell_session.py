from __future__ import annotations

import asyncio
import base64
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

import console_session
from gesture_input import GestureInput


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(.01)


class FakeClient:
    def __init__(self):
        self.events = asyncio.Queue()
        for name in ('connect', 'close', 'send_event', 'create_response',
                     'truncate_conversation_item', 'send_input_audio'):
            setattr(self, name, AsyncMock())

    async def receive_forever(self, handler):
        while True:
            event = await self.events.get()
            try:
                if isinstance(event, Exception):
                    raise event
                await handler(event)
            finally:
                self.events.task_done()


class FakeAudio:
    def __init__(self):
        self.start, self.stop = AsyncMock(), AsyncMock()
        self.buffered = 0
        self.queued = []

    def set_status_callback(self, callback):
        pass

    async def read_input_chunk(self):
        await asyncio.Event().wait()

    def queue_output_audio(self, pcm, **kwargs):
        self.queued.append(pcm)
        self.buffered += 1
        return 1

    def get_buffered_output_duration(self):
        return self.buffered

    def get_played_output_duration_ms(self):
        return 100

    def clear_output_audio(self):
        self.buffered = 0

    def reset_output_tracking(self):
        pass


class FarewellSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, self.audio = FakeClient(), FakeAudio()
        self.controls = asyncio.Queue()
        self.task = None
        self.offset = 0
        self.console_command = None
        self.clock = SimpleNamespace(monotonic=lambda: time.monotonic() + self.offset,
                                     time=time.time)
        self.patches = [patch.object(console_session, 'poll_console_command',
                                    side_effect=lambda: self.console_command),
                        patch.object(console_session, 'time', self.clock),
                        patch('gesture_input.time', self.clock),
                        patch.object(console_session.local_tools, 'execute',
                            side_effect=lambda name, args: {'action': 'end_session'}
                            if name == 'end_session' else {'tasks': []})]
        for patched in self.patches:
            patched.start()

    async def asyncTearDown(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        for patched in reversed(self.patches):
            patched.stop()

    async def start(self, tts=None, gesture=False):
        self.gesture = GestureInput() if gesture else None
        if self.gesture:
            self.gesture.start, self.gesture.close = Mock(), Mock()
        self.task = asyncio.create_task(console_session.run_console_session(
            self.client, self.audio, 60, False, tts_client=tts,
            session_control=self.controls, gesture_input=self.gesture))
        await until(lambda: self.client.connect.await_count == 1)

    async def event(self, kind, **fields):
        await self.client.events.put({'type': kind, **fields})
        await asyncio.wait_for(self.client.events.join(), 2)

    async def user(self, text):
        await self.event('conversation.item.input_audio_transcription.completed', transcript=text)

    async def begin(self, rid):
        await self.event('response.created', response={'id': rid})

    async def text(self, rid, text):
        await self.event('response.output_text.done', response_id=rid, text=text)

    async def done(self, rid, outputs=None):
        await self.event('response.done', response={'id': rid, 'status': 'completed',
            'output': outputs if outputs is not None else [{'type': 'message', 'id': 'message-' + rid}]})

    async def tool_end(self):
        await self.user('수고했어 가봐')
        await self.begin('tool')
        await self.text('tool', '대화를 종료할게.')  # Tool preamble must remain suppressed.
        await self.done('tool', [{'type': 'function_call', 'name': 'end_session',
                                  'call_id': 'end1', 'arguments': '{}'}])
        self.assertEqual(self.client.create_response.await_count, 2)

    async def finish(self, reason='sleep'):
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result[0], reason)
        self.audio.stop.assert_awaited_once()
        self.client.close.assert_awaited_once()
        return result

    async def test_tool_farewell_waits_for_slow_synthesis_then_output_drain(self):
        started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
        spoken = []

        async def stream(text, **kwargs):
            spoken.append(text)
            started.set()
            await release.wait()
            yield b'farewell'
            finished.set()

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.tool_end()
        self.assertEqual(spoken, [])
        await self.begin('farewell')
        await self.text('farewell', '응, 다음에 또 얘기하자.')
        await self.done('farewell')
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.sleep(.15)
        self.offset += 15  # Virtual time: cold synthesis is allowed to exceed ten seconds.
        await asyncio.sleep(.15)
        self.assertFalse(self.task.done())
        self.audio.stop.assert_not_awaited()
        release.set()
        await asyncio.wait_for(finished.wait(), 2)
        await asyncio.sleep(.15)
        self.assertFalse(self.task.done())  # TTS finished; the speaker still has PCM.
        self.audio.buffered = 0
        result = await self.finish()
        self.assertEqual(spoken, ['응, 다음에 또 얘기하자'])
        self.assertEqual([t['text'] for t in result[1] if t['role'] == 'assistant'],
                         ['응, 다음에 또 얘기하자.'])
        self.assertEqual(self.audio.queued, [b'farewell'])

    async def test_keyword_farewell_without_tool_is_also_spoken(self):
        spoken = []

        async def stream(text, **kwargs):
            spoken.append(text)
            yield b'farewell'

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.user('대화 종료')
        await self.begin('farewell')
        await self.text('farewell', '응, 잘 쉬어.')
        await self.done('farewell')
        await until(lambda: bool(self.audio.queued))
        self.audio.buffered = 0
        await self.finish()
        self.assertEqual(spoken, ['응, 잘 쉬어'])

    async def test_direct_realtime_farewell_waits_for_output(self):
        await self.start()
        await self.tool_end()
        await self.begin('farewell')
        await self.event('response.output_audio.delta', response_id='farewell',
            item_id='message-farewell', content_index=0,
            delta=base64.b64encode(b'farewell').decode())
        await self.event('response.output_audio_transcript.done', response_id='farewell',
                         transcript='응, 잘 쉬어.')
        await self.done('farewell')
        await asyncio.sleep(.15)
        self.assertFalse(self.task.done())
        self.audio.buffered = 0
        result = await self.finish()
        self.assertEqual(result[1][-1]['text'], '응, 잘 쉬어.')

    async def test_manual_end_remains_immediate_during_slow_farewell(self):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def stream(text, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
                yield b'unreachable'
            finally:
                cancelled.set()

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.tool_end()
        await self.begin('farewell')
        await self.text('farewell', '응, 잘 쉬어.')
        await self.done('farewell')
        await asyncio.wait_for(started.wait(), 2)
        await self.controls.put('sleep')
        await self.finish()
        self.assertTrue(cancelled.is_set())
        self.assertEqual(self.audio.queued, [])

    async def assert_console_end_during_farewell(self, command, reason):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def stream(text, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
                yield b'unreachable'
            finally:
                cancelled.set()

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.tool_end()
        await self.begin('farewell')
        await self.text('farewell', '응, 잘 쉬어.')
        await self.done('farewell')
        await asyncio.wait_for(started.wait(), 2)
        self.console_command = command
        await self.finish(reason)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(self.audio.queued, [])

    async def test_console_exit_remains_immediate_during_slow_farewell(self):
        await self.assert_console_end_during_farewell('/exit', 'exit')

    async def test_console_sleep_remains_immediate_during_slow_farewell(self):
        await self.assert_console_end_during_farewell('/sleep', 'sleep')

    async def test_gesture_stop_cancels_slow_farewell_and_keeps_listening(self):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def stream(text, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
                yield b'unreachable'
            finally:
                cancelled.set()

        await self.start(SimpleNamespace(stream_pcm=stream), gesture=True)
        await self.tool_end()
        await self.begin('farewell')
        await self.text('farewell', '응, 잘 쉬어.')
        await self.done('farewell')
        await asyncio.wait_for(started.wait(), 2)
        self.offset += 15
        self.gesture.events.put(self.clock.monotonic())
        await asyncio.wait_for(cancelled.wait(), 2)
        await asyncio.sleep(.15)
        self.assertFalse(self.task.done())
        self.client.send_event.assert_any_await(
            {'type': 'conversation.item.delete', 'item_id': 'message-farewell'})
        await self.controls.put('sleep')
        result = await self.finish()
        self.assertEqual([t for t in result[1] if t['role'] == 'assistant'], [])

    async def test_disconnect_during_farewell_cancels_pending_tts(self):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def stream(text, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
                yield b'unreachable'
            finally:
                cancelled.set()

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.tool_end()
        await self.begin('farewell')
        await self.text('farewell', '응, 잘 쉬어.')
        await self.done('farewell')
        await asyncio.wait_for(started.wait(), 2)
        await self.client.events.put(RuntimeError('synthetic disconnect'))
        await self.finish('error')
        self.assertTrue(cancelled.is_set())

    async def test_tts_timeout_exits_without_hanging(self):
        async def stream(text, **kwargs):
            raise TimeoutError('synthetic transport timeout')
            yield b'unreachable'

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.tool_end()
        await self.begin('farewell')
        await self.text('farewell', '응, 잘 쉬어.')
        await self.done('farewell')
        await self.finish()
        self.assertEqual(self.audio.queued, [])


if __name__ == '__main__':
    unittest.main()
