"""Offline Desk -> real Live transport/session -> mocked relay and memory.

Every transport, device, tool execution and memory operation terminates in a fake.
No config loader, environment key, device enumeration or listening server is used.
"""
import asyncio
import base64
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import live_client
import live_session
from pc_test_app.backend import Desk


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(.005)


def transcript(role, text, start, end, identifier):
    return dict(type='session.' + ('input' if role == 'user' else 'output') + '_transcript.delta',
                event_id=identifier, delta=text, start_ms=start, end_ms=end)


def nested(kind, **fields):
    event = dict(type=kind, **fields)
    if kind in ('response.created', 'response.completed'):
        event['response'] = dict(id='response-synthetic',
            status='completed' if kind == 'response.completed' else 'in_progress', output=[])
    else:
        event['response_id'] = 'response-synthetic'
    return dict(type='response.event', delegation_id='delegation-synthetic', event=event)


class RelaySocket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []
        self.final_events = []
        self.closed = False

    def feed(self, event):
        self.events.put_nowait(json.dumps(event, ensure_ascii=False))

    async def send(self, raw):
        event = json.loads(raw)
        self.sent.append(event)
        if event['type'] == 'session.start':
            self.feed(dict(type='session.started', session=dict(id='session-synthetic')))
        elif event['type'] == 'session.close':
            for final in self.final_events:
                self.feed(final)
            self.feed(dict(type='session.closed', session=dict(id='session-synthetic')))

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.events.get()
        if event is None:
            raise StopAsyncIteration
        return event

    async def close(self):
        self.closed = True
        self.events.put_nowait(None)


class AudioDevice:
    def __init__(self):
        self.input = asyncio.Queue()
        self.started = self.stopped = False
        self.output = []
        self.buffered = 0
        self.clears = 0

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def read_input_chunk(self):
        return await self.input.get()

    def queue_output_audio(self, pcm):
        self.output.append(pcm)
        self.buffered += len(pcm) / 48000

    def get_buffered_output_duration(self):
        return self.buffered

    def clear_output_audio(self):
        self.buffered = 0
        self.clears += 1

    def reset_output_tracking(self):
        pass


class LiveRoundtripTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.socket, self.audio = RelaySocket(), AudioDevice()
        self.connector = self.enterContext(patch.object(live_client, 'NoRedirectConnect',
            new=AsyncMock(return_value=self.socket)))
        self.audio_factory = self.enterContext(patch('pc_test_app.backend.ObservedAudio',
            return_value=self.audio))
        self.execute = self.enterContext(patch.object(live_session.local_tools, 'execute',
            return_value={'ok': True, 'tasks': [{'title': 'synthetic task'}]}))
        self.enterContext(patch('tools.set_memory_server_config'))
        self.enterContext(patch('tools.set_default_location'))
        self.desk = Desk()
        self.desk._config = SimpleNamespace(memory_server_url='https://relay.example',
            memory_user_id='synthetic-user', memory_api_key='test-secret',
            tts_max_chars=180,
            profile=SimpleNamespace(instructions='synthetic profile', chunk_ms=100,
                input_device=None, output_device=None, awake_idle_seconds=60))
        self.desk.conversation_mode = self.desk._session_mode = 'live'
        self.desk.diagnostic = self.desk.config_ready = True
        self.desk.session_started = time.monotonic()
        session_id = '00000000-0000-4000-8000-000000000001'
        counts = {key: 0 for key in ('created', 'updated', 'cancelled', 'completed', 'duplicates', 'stale')}
        self.memory = Mock(
            verify=AsyncMock(return_value=True),
            get_memory_pack=AsyncMock(return_value={'text': 'synthetic memory context'}),
            save_session=AsyncMock(return_value={
                'session_id': session_id, 'memory_queue': {'enqueued': True},
                'extract_result': {'status': 'waiting', 'pending_count': 1,
                    'task_processing': {'status': 'done', 'remaining': 0, 'counts': counts,
                        'processed': [{'status': 'done', 'processed': True,
                            'session_id': session_id, 'result': counts}]}}}),
            get_task_processing_status=AsyncMock(side_effect=AssertionError('No recovery GET expected')))
        self.desk.memory = lambda: self.memory
        self.desk.tts = Mock(side_effect=AssertionError('Native Live must not use TTS'))
        self.task = None

    async def asyncTearDown(self):
        if self.task is not None and not self.task.done():
            self.desk.gesture.press()
            try:
                await asyncio.wait_for(self.task, 3)
            except (Exception, asyncio.CancelledError):
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
        await self.desk.close()

    async def roundtrip(self, *, save):
        self.desk.save_raw = save
        self.task = asyncio.create_task(self.desk._real_session())
        self.desk.session_task = self.task
        await until(lambda: self.audio.started)
        self.assertEqual(self.desk.ui.state['mode'], 'listening')
        pcm = b'\xe8\x03' * 80
        await self.audio.input.put(SimpleNamespace(pcm16=pcm))
        await until(lambda: any(e['type'] == 'session.input_audio.append' for e in self.socket.sent))
        self.socket.feed(transcript('user', '  일정\n', 0, 10, 'input-first'))
        self.socket.feed(dict(type='session.delegation.created', target='responses',
            delegation_id='delegation-synthetic', response_id='response-synthetic'))
        self.socket.feed(nested('response.created'))
        tool_item = dict(type='function_call', call_id='call-synthetic', name='list_tasks',
            arguments='{"task_date":"2030-01-01","response_mode":"priority"}')
        self.socket.feed(nested('response.output_item.done', item=tool_item))
        self.socket.feed(nested('response.output_item.done', item=tool_item))
        self.socket.feed(nested('response.completed'))
        await until(lambda: any(e['type'] == 'response.create' for e in self.socket.sent))
        self.socket.feed(transcript('assistant', '조회 답변. ', 20, 30, 'output-first'))
        self.socket.feed(dict(type='session.output_audio.delta', delta=base64.b64encode(pcm).decode('ascii')))
        await until(lambda: len(self.audio.output) == 1 and len(self.desk.transcripts) == 2)

        # These arrive only after STOP has requested session.close.
        late_call = dict(tool_item, call_id='call-after-stop')
        self.socket.final_events = [
            transcript('user', ' 마지막 입력 ', 40, 50, 'input-final'),
            transcript('assistant', 'unplayed late words', 60, 70, 'output-late'),
            dict(type='session.output_audio.delta', delta=base64.b64encode(pcm).decode('ascii')),
            nested('response.output_item.done', item=late_call),
        ]
        await self.desk.command({'type': 'stop'})
        await asyncio.wait_for(self.task, 3)

        expected = [{'role': 'user', 'text': '  일정\n'},
                    {'role': 'assistant', 'text': '조회 답변. '},
                    {'role': 'user', 'text': ' 마지막 입력 '}]
        self.assertEqual([{'role': row['role'], 'text': row['text']} for row in self.desk.transcripts], expected)
        if save:
            self.memory.save_session.assert_awaited_once_with(expected, extract=True)
            self.assertEqual(self.desk.memory_save['raw']['status'], 'saved')
            self.assertEqual(self.desk.memory_save['tasks']['status'], 'done')
        else:
            self.memory.save_session.assert_not_awaited()
        self.memory.get_task_processing_status.assert_not_awaited()
        self.execute.assert_called_once_with('list_tasks', {'task_date': '2030-01-01', 'response_mode': 'priority'})
        self.desk.tts.assert_not_called()
        self.assertTrue(self.audio.stopped)
        self.assertEqual(self.audio.output, [pcm])
        self.assertEqual(self.audio.buffered, 0)
        self.assertTrue(self.socket.closed)
        self.assertIn('Live STOP', self.desk.ui.state['notice'])
        self.assertEqual(self.audio_factory.call_args.kwargs['sample_rate'], 24000)

        args, transport = self.connector.call_args
        self.connector.assert_awaited_once()
        self.assertEqual(args[0], 'wss://relay.example/users/synthetic-user/live/session')
        self.assertEqual(transport['additional_headers'], {'X-API-Key': 'test-secret'})
        kinds = [e['type'] for e in self.socket.sent]
        self.assertEqual(kinds.count('session.start'), 1)
        self.assertEqual(kinds.count('session.close'), 1)
        self.assertEqual(kinds.count('response.create'), 1)
        self.assertEqual(kinds.count('response.item.create'), 1)
        self.assertNotIn('response.cancel', kinds)
        self.assertNotIn('session.response.cancel', kinds)
        start = self.socket.sent[0]['session']
        self.assertNotIn('tools', start)
        self.assertNotIn('tools', start['delegation']['responses'])
        self.assertIn('synthetic memory context', start['delegation']['responses']['instructions'])
        self.assertNotIn('synthetic memory context', start['instructions'])
        result = next(e for e in self.socket.sent if e['type'] == 'response.item.create')
        self.assertEqual(result['item']['call_id'], 'call-synthetic')
        self.assertEqual(json.loads(result['item']['output']), self.execute.return_value)
        uplink = next(e for e in self.socket.sent if e['type'] == 'session.input_audio.append')
        self.assertEqual(base64.b64decode(uplink['audio']), pcm)

    async def test_complete_mock_roundtrip_stores_original_once_when_enabled(self):
        await self.roundtrip(save=True)

    async def test_complete_mock_roundtrip_does_not_store_when_disabled(self):
        await self.roundtrip(save=False)


if __name__ == '__main__':
    unittest.main()
