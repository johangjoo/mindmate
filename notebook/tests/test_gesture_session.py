from __future__ import annotations

import asyncio
import base64
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from console_session import run_console_session
from gesture_input import GestureInput
from ui_bridge import KioskBridge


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
            await handler(await self.events.get())


class FakeAudio:
    def __init__(self):
        self.start, self.stop = AsyncMock(), AsyncMock()
        self.input = asyncio.Queue()
        self.buffered = 0
        self.queued = []

    def set_status_callback(self, callback):
        pass

    async def read_input_chunk(self):
        return await self.input.get()

    def queue_output_audio(self, data):
        self.queued.append(data)
        self.buffered += 5
        return 5

    def get_buffered_output_duration(self):
        return self.buffered

    def get_played_output_duration_ms(self):
        return 120

    def clear_output_audio(self):
        self.buffered = 0

    def reset_output_tracking(self):
        pass


class GestureSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, self.audio = FakeClient(), FakeAudio()
        self.gesture = GestureInput()
        self.gesture.start, self.gesture.close = Mock(), Mock()
        self.ui = KioskBridge('study')
        self.exit = False
        self.poll = patch('console_session.poll_console_command', side_effect=lambda: '/exit' if self.exit else None)
        self.poll.start()
        self.task = None

    async def asyncTearDown(self):
        self.exit = True
        if self.task:
            try:
                await asyncio.wait_for(self.task, 2)
            finally:
                self.poll.stop()
        else:
            self.poll.stop()

    async def start(self, tts=None):
        self.task = asyncio.create_task(run_console_session(
            self.client, self.audio, 60, False, tts_client=tts,
            gesture_input=self.gesture, ui=self.ui))
        await until(lambda: self.gesture.start.called)

    async def event(self, kind, **fields):
        await self.client.events.put(dict(type=kind, **fields))
        await asyncio.sleep(.01)

    async def begin(self, rid='r1'):
        await self.event('response.created', response={'id': rid})

    async def audio_delta(self, rid='r1'):
        await self.event('response.output_audio.delta', response_id=rid, item_id='item-' + rid,
                         content_index=0, delta=base64.b64encode(b'pcm').decode())

    async def stop(self):
        self.gesture.events.put(time.monotonic())
        await until(lambda: self.audio.buffered == 0)

    async def finish(self):
        self.exit = True
        result = await asyncio.wait_for(self.task, 2)
        self.gesture.close.assert_called_once()
        self.client.close.assert_awaited_once()
        return result

    async def test_direct_audio_cancels_truncates_ignores_late_events_then_answers_again(self):
        await self.start()
        await self.begin()
        await self.audio_delta()
        await self.event('response.output_audio_transcript.done', response_id='r1', transcript='unheard ending')
        await self.stop()
        self.client.send_event.assert_any_await({'type': 'response.cancel', 'response_id': 'r1'})
        self.client.truncate_conversation_item.assert_awaited_once_with('item-r1', 0, 120)
        self.assertEqual(self.ui.state['mode'], 'listening')
        await self.audio_delta()
        await self.event('response.output_text.done', response_id='r1', text='late text')
        # New speech waits for the canceled response.done before requesting a response.
        await self.event('conversation.item.input_audio_transcription.completed', transcript='다른 이야기 해줘')
        self.client.create_response.assert_not_awaited()
        await self.event('response.done', response={'id': 'r1', 'output': []})
        self.client.create_response.assert_awaited_once()
        self.assertEqual(len(self.audio.queued), 1)
        await self.begin('r2')
        await self.audio_delta('r2')
        self.assertEqual(len(self.audio.queued), 2)
        result = await self.finish()
        self.assertEqual(result[1], [{'role': 'user', 'text': '다른 이야기 해줘'}])

    async def test_completed_response_buffer_can_be_stopped_without_cancel(self):
        await self.start()
        await self.begin()
        await self.audio_delta()
        await self.event('response.done', response={'id': 'r1', 'output': []})
        await self.stop()
        self.client.send_event.assert_not_awaited()
        self.client.truncate_conversation_item.assert_awaited_once()
        await self.finish()

    async def test_tts_cancellation_does_not_reblock_mic_or_resurrect_audio(self):
        canceled = asyncio.Event()

        async def stream(text, **kwargs):
            yield b'first'
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                canceled.set()
                yield b'late'  # A misbehaving transport still cannot restart playback.

        await self.start(SimpleNamespace(stream_pcm=stream))
        await self.begin()
        await self.event('response.output_text.done', response_id='r1', text='합성할 문장입니다.')
        await self.event('response.done', response={'id': 'r1', 'output': [{'type': 'message', 'id': 'text1'}]})
        await until(lambda: self.audio.buffered > 0)
        stale = time.time()
        await self.stop()
        await until(canceled.is_set)
        self.client.send_event.assert_any_await({'type': 'conversation.item.delete', 'item_id': 'text1'})
        self.client.truncate_conversation_item.assert_not_awaited()
        await asyncio.sleep(.25)
        await self.audio.input.put(SimpleNamespace(pcm16=b'echo', captured_at=stale))
        await self.audio.input.put(SimpleNamespace(pcm16=b'user', captured_at=time.time()))
        await until(lambda: self.client.send_input_audio.await_count > 0)
        self.client.send_input_audio.assert_awaited_once_with(b'user')
        self.assertEqual(self.audio.queued, [b'first'])
        result = await self.finish()
        self.assertEqual(result[1], [])

    async def test_idle_gesture_and_worker_failure_leave_voice_running(self):
        await self.start()
        self.gesture.events.put(time.monotonic())
        self.gesture.error = 'camera missing'
        await asyncio.sleep(.12)
        self.client.send_event.assert_not_awaited()
        self.assertFalse(self.task.done())
        self.assertIn('카메라', self.ui.state['notice'])
        await self.begin()
        await self.audio_delta()
        self.assertEqual(self.audio.buffered, 5)
        await self.finish()

    async def test_gesture_cancels_farewell_exit_and_stays_listening(self):
        await self.start()
        await self.event('conversation.item.input_audio_transcription.completed', transcript='대화 종료')
        await self.begin()
        await self.audio_delta()
        await self.event('response.done', response={'id': 'r1', 'output': []})
        await asyncio.sleep(.12)
        await self.stop()
        await asyncio.sleep(.15)
        self.assertFalse(self.task.done())
        self.assertEqual(self.ui.state['mode'], 'listening')
        await self.finish()


if __name__ == '__main__':
    unittest.main()
