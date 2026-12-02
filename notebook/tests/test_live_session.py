"""T118 Live session tests with synthetic audio/events and mocked tool calls."""
import asyncio
import base64
from copy import deepcopy
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
import live_session
from live_session import TranscriptBuffer, run_live_session


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(.005)


def transcript(role, text, start, end, identifier):
    return dict(type='session.'+('input' if role == 'user' else 'output')+'_transcript.delta',
                delta=text, start_ms=start, end_ms=end, event_id=identifier)


def nested(kind, *, delegation='d1', response='r1', **fields):
    event = dict(type=kind, **fields)
    if kind in ('response.created', 'response.completed', 'response.failed'):
        event['response'] = dict(id=response, status='completed' if kind == 'response.completed' else 'in_progress', output=[])
    else:
        event['response_id'] = response
    return dict(type='response.event', delegation_id=delegation, event=event)


def call(identifier='c1', name='get_current_time', arguments='{}', **kwargs):
    return nested('response.output_item.done', item=dict(type='function_call', call_id=identifier,
                  name=name, arguments=arguments), **kwargs)


class FakeAudio:
    def __init__(self):
        self.input = asyncio.Queue()
        self.started = self.stopped = False
        self.queued = []
        self.buffered = 0
        self.clears = 0

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def read_input_chunk(self):
        return await self.input.get()

    def queue_output_audio(self, pcm):
        self.queued.append(pcm)
        self.buffered += .1

    def get_buffered_output_duration(self):
        return self.buffered

    def clear_output_audio(self):
        self.buffered = 0
        self.clears += 1

    def reset_output_tracking(self):
        pass


class FakeClient:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent, self.audio = [], []
        self.connect_calls = self.close_calls = 0
        self.connected = asyncio.Event()
        self.close_entered = asyncio.Event()
        self.connect_gate = self.close_gate = None
        self.final_events = []

    async def connect(self):
        self.connect_calls += 1
        if self.connect_gate is not None:
            await self.connect_gate.wait()
        self.connected.set()

    async def send_event(self, value):
        self.sent.append(deepcopy(value))

    async def send_input_audio(self, value):
        self.audio.append(value)

    async def receive_events(self, handler):
        while True:
            event = await self.events.get()
            if event is None:
                return
            if isinstance(event, Exception):
                raise event
            await handler(event)

    async def close(self):
        self.close_calls += 1
        self.close_entered.set()
        if self.close_gate is not None:
            await self.close_gate.wait()
        for event in self.final_events:
            await self.events.put(event)
        await self.events.put(dict(type='session.closed'))
        await self.events.put(None)
        return True


class TranscriptTests(unittest.TestCase):
    def test_timeline_order_exact_spaces_and_repeated_words(self):
        buffer = TranscriptBuffer()
        rows = [transcript('user', ' again ', 30, 40, 'b'),
                transcript('user', '  again', 10, 20, 'a'),
                transcript('assistant', ' reply\n', 50, 60, 'c')]
        for event in rows + [rows[0]]:
            buffer.append(event)
        self.assertEqual(buffer.turns(), [dict(role='user', text='  again again '),
                                         dict(role='assistant', text=' reply\n')])
        self.assertEqual(buffer.fragments[0]['event_id'], 'b')
        self.assertEqual(buffer.fragments[0]['start_ms'], 30)

    def test_no_text_based_deduplication_or_invalid_timeline(self):
        buffer = TranscriptBuffer()
        for identifier in ('a', 'b'):
            self.assertTrue(buffer.append(transcript('user', 'yes ', 1, 2, identifier)))
        for start, end in ((True, 2), (3, 2), (-1, 2), (float('nan'), 2)):
            self.assertFalse(buffer.append(transcript('user', 'bad', start, end, str(start))))
        self.assertEqual(buffer.turns(), [dict(role='user', text='yes yes ')])


class LiveSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, self.audio = FakeClient(), FakeAudio()
        self.controls = asyncio.Queue()
        self.snapshots, self.ui_updates = [], []
        self.ui = SimpleNamespace(update=lambda **fields:self.ui_updates.append((fields, self.audio.stopped)))
        self.session = None
        self.releases = []

    async def asyncTearDown(self):
        for event in self.releases:
            event.set()
        if self.client.close_gate is not None:
            self.client.close_gate.set()
        if self.client.connect_gate is not None:
            self.client.connect_gate.set()
        if self.session is not None and not self.session.done():
            await self.controls.put('sleep')
            await asyncio.wait_for(self.session, 3)

    async def start(self, **kwargs):
        timeout = kwargs.pop('idle_timeout', 60)
        self.session = asyncio.create_task(run_live_session(
            self.client, self.audio, timeout, ui=self.ui, session_control=self.controls,
            on_transcript=lambda rows:self.snapshots.append(rows), **kwargs))
        await until(lambda:self.audio.started)

    async def send(self, *events):
        for event in events:
            await self.client.events.put(event)
        await asyncio.sleep(.015)

    async def finish(self, command='sleep'):
        await self.controls.put(command)
        return await asyncio.wait_for(self.session, 2)

    async def test_microphone_waits_for_start_ack_then_remains_duplex(self):
        self.client.connect_gate = asyncio.Event()
        self.session = asyncio.create_task(run_live_session(self.client, self.audio, 60, session_control=self.controls))
        await until(lambda:self.client.connect_calls == 1)
        self.assertFalse(self.audio.started)
        self.client.connect_gate.set()
        await until(lambda:self.audio.started)
        event = dict(type='session.output_audio.delta', event_id='pcm1', delta=base64.b64encode(b'\x01\x00').decode())
        await self.send(event, event)
        await self.audio.input.put(SimpleNamespace(pcm16=b'\x02\x00'))
        await until(lambda:self.client.audio)
        self.assertEqual(self.audio.queued, [b'\x01\x00'])
        self.assertEqual(self.client.audio, [b'\x02\x00'])
        self.assertEqual(self.client.sent, [])
        await self.finish()

    async def test_close_drain_flushes_original_input_but_drops_late_output(self):
        await self.start()
        await self.send(transcript('user', '  first', 0, 10, 't1'))
        self.client.final_events = [transcript('user', ' last\n', 10, 20, 't2'),
                                    transcript('assistant', 'not heard', 30, 40, 't3')]
        result = await self.finish()
        self.assertEqual(result[1], [dict(role='user', text='  first last\n')])
        self.assertEqual(self.snapshots[-1], result[1])
        self.assertTrue(self.audio.stopped)
        self.assertTrue(all(stopped for fields, stopped in self.ui_updates if fields.get('mode') == 'closing'))
        self.assertEqual(self.client.close_calls, 1)

    async def test_stop_has_no_ack_or_transcript_resume_and_drops_late_audio(self):
        self.client.close_gate = asyncio.Event()
        await self.start()
        await self.send(dict(type='session.output_audio.delta', delta='AQI='))
        await self.controls.put('stop')
        await self.client.close_entered.wait()
        self.assertEqual(self.audio.buffered, 0)
        self.assertTrue(self.audio.stopped)
        await self.send(dict(type='session.instructions.appended'),
                        dict(type='session.output_audio.delta', delta='AwQ='),
                        transcript('user', 'new words', 20, 30, 'after'))
        self.assertEqual(self.audio.queued, [b'\x01\x02'])
        self.assertEqual(self.client.sent, [])
        self.client.close_gate.set()
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[0], 'stop')
        self.assertEqual(self.client.connect_calls, 1)

    async def test_gesture_stop_closes_and_preserves_shared_camera_owner(self):
        gesture = SimpleNamespace(start=Mock(), take_stop=Mock(return_value=False), close=Mock())
        await self.start(gesture_input=gesture, shared_gesture=True)
        gesture.take_stop.return_value = True
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[0], 'stop')
        gesture.start.assert_called_once()
        gesture.close.assert_not_called()

    async def test_function_call_is_executed_once_and_continued_once(self):
        with patch.object(live_session.local_tools, 'execute', return_value={'ok': True}) as execute:
            await self.start()
            await self.send(nested('response.created'), call(), call(), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 2)
            await self.send(call(), nested('response.completed'))
            execute.assert_called_once_with('get_current_time', {})
            self.assertEqual([event['type'] for event in self.client.sent], ['response.item.create', 'response.create'])
            self.assertEqual(self.client.sent[0]['item']['call_id'], 'c1')
            self.assertNotIn('delegation_id', self.client.sent[0])
            await self.finish()

    async def test_parallel_results_wait_for_all_calls_and_backend_completion(self):
        entered, release = threading.Event(), threading.Event()
        self.releases.append(release)
        def execute(name, args):
            if args.get('slow'):
                entered.set();release.wait(2)
            return {'ok': True}
        with patch.object(live_session.local_tools, 'execute', side_effect=execute):
            await self.start()
            await self.send(nested('response.created'), call('fast'), call('slow', arguments='{"slow":true}'))
            await until(entered.is_set)
            self.assertEqual(self.client.sent, [])
            await self.send(nested('response.completed'))
            self.assertEqual(self.client.sent, [])
            release.set()
            await until(lambda:len(self.client.sent) == 3)
            self.assertEqual([event['type'] for event in self.client.sent],
                             ['response.item.create', 'response.item.create', 'response.create'])
            await self.finish()

    async def test_stale_response_result_and_late_created_cannot_restore_old_epoch(self):
        entered, release = threading.Event(), threading.Event()
        self.releases.append(release)
        def execute(name, args):
            if args.get('old'):
                entered.set();release.wait(2)
            return {'ok': True}
        with patch.object(live_session.local_tools, 'execute', side_effect=execute):
            await self.start()
            await self.send(nested('response.created'), call('old', arguments='{"old":true}'), nested('response.completed'))
            await until(entered.is_set)
            await self.send(nested('response.created', response='r2'), call('new', response='r2'),
                            nested('response.completed', response='r2'), nested('response.created'))
            await until(lambda:len(self.client.sent) == 2)
            release.set()
            await asyncio.sleep(.03)
            self.assertEqual([event['item']['call_id'] for event in self.client.sent if 'item' in event], ['new'])
            await self.finish()

    async def test_stop_during_tool_execution_never_sends_late_result(self):
        entered, release = threading.Event(), threading.Event()
        self.releases.append(release)
        def execute(name, args):
            entered.set();release.wait(2)
            return {'private': 'late result'}
        with patch.object(live_session.local_tools, 'execute', side_effect=execute):
            await self.start()
            await self.send(nested('response.created'), call(), nested('response.completed'))
            await until(entered.is_set)
            result = await self.finish('stop')
            release.set()
            await asyncio.sleep(.02)
            self.assertEqual(result[0], 'stop')
            self.assertEqual(self.client.sent, [])

    async def test_large_korean_tool_output_becomes_safe_error_before_transport(self):
        value = {'text': '가'*45000}
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        self.assertLess(len(encoded), 65536)
        self.assertGreater(len(encoded.encode('utf-8')), 128*1024)
        with patch.object(live_session.local_tools, 'execute', return_value=value) as execute:
            await self.start()
            await self.send(nested('response.created'), call(), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 2)
            output = self.client.sent[0]['item']['output']
            self.assertLessEqual(len(output.encode('utf-8')), 128*1024)
            self.assertEqual(json.loads(output), {'ok': False, 'message': '도구 결과를 확인하지 못했습니다.'})
            execute.assert_called_once_with('get_current_time', {})
            self.assertEqual(self.client.sent[1]['type'], 'response.create')
            await self.finish()

    async def test_tool_output_utf8_and_existing_character_limit_boundaries(self):
        overhead = len(json.dumps({'text': ''}, ensure_ascii=False))
        korean_count, ascii_count = divmod(128*1024-overhead, 3)
        exact_utf8_text = '가'*korean_count+'a'*ascii_count
        cases = [('utf8_exact', exact_utf8_text, True),
                 ('utf8_over', exact_utf8_text+'a', False),
                 ('characters_exact', 'a'*(65536-overhead), True),
                 ('characters_over', 'a'*(65537-overhead), False)]
        await self.start()
        for index, (label, text, allowed) in enumerate(cases):
            with self.subTest(case=label):
                value = {'text': text}
                encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
                if label.startswith('utf8'):
                    self.assertEqual(len(encoded.encode('utf-8')), 128*1024+(label == 'utf8_over'))
                    self.assertLess(len(encoded), 65536)
                else:
                    self.assertEqual(len(encoded), 65536+(label == 'characters_over'))
                response_id = 'boundary-'+label
                with patch.object(live_session.local_tools, 'execute', return_value=value):
                    await self.send(nested('response.created', response=response_id),
                        call(label, response=response_id), nested('response.completed', response=response_id))
                    await until(lambda:len(self.client.sent) == (index+1)*2)
                output = self.client.sent[-2]['item']['output']
                self.assertLessEqual(len(output.encode('utf-8')), 128*1024)
                self.assertLessEqual(len(output), 65536)
                if allowed:
                    self.assertTrue(output == encoded, 'An in-limit result must remain unchanged.')
                else:
                    self.assertEqual(json.loads(output), {'ok': False, 'message': '도구 결과를 확인하지 못했습니다.'})
                self.assertEqual(self.client.sent[-1]['type'], 'response.create')
        await self.finish()

    async def test_stop_discards_late_oversized_korean_tool_result_without_fallback_send(self):
        entered, release, completed = threading.Event(), threading.Event(), threading.Event()
        self.releases.append(release)
        def execute(name, args):
            entered.set()
            release.wait(2)
            completed.set()
            return {'text': '가'*45000}
        with patch.object(live_session.local_tools, 'execute', side_effect=execute) as execute_mock:
            await self.start()
            await self.send(nested('response.created'), call(), nested('response.completed'))
            await until(entered.is_set)
            result = await self.finish('stop')
            self.assertEqual(result[0], 'stop')
            self.assertEqual(self.client.sent, [])
            release.set()
            await until(completed.is_set)
            await asyncio.sleep(.02)
            self.assertEqual(self.client.sent, [])
            self.assertEqual(self.client.close_calls, 1)
            execute_mock.assert_called_once_with('get_current_time', {})

    async def test_unknown_tool_and_invalid_arguments_do_not_execute(self):
        with patch.object(live_session.local_tools, 'execute') as execute:
            await self.start()
            await self.send(nested('response.created'), call('bad-name', name='switch_character'),
                            call('bad-json', arguments='{"x":1,"x":2}'), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 3)
            execute.assert_not_called()
            self.assertTrue(all('false' in event['item']['output'] for event in self.client.sent if 'item' in event))
            await self.finish()

    async def test_unscoped_and_realtime_tool_events_do_not_execute(self):
        with patch.object(live_session.local_tools, 'execute') as execute:
            await self.start()
            await self.send(call(), dict(type='response.done', response=dict(output=[call()['event']['item']])),
                            nested('response.created'), call('other', response='unknown'))
            execute.assert_not_called()
            self.assertEqual(self.client.sent, [])
            await self.finish()

    async def test_tool_exception_is_sanitized_and_end_action_closes_once(self):
        with patch.object(live_session.local_tools, 'execute', side_effect=RuntimeError('private error')):
            await self.start()
            await self.send(nested('response.created'), call(), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 2)
            self.assertNotIn('private error', str(self.client.sent))
        with patch.object(live_session.local_tools, 'execute', return_value={'action': 'end_session'}):
            await self.send(nested('response.created', response='r2'), call('end', name='end_session', response='r2'),
                            nested('response.completed', response='r2'))
            result = await asyncio.wait_for(self.session, 2)
            self.assertEqual(result[0], 'sleep')
            self.assertEqual(self.client.close_calls, 1)

    async def test_receiver_failure_preserves_transcript_and_never_reconnects(self):
        await self.start()
        await self.send(transcript('user', 'exact words ', 0, 1, 'u'))
        await self.client.events.put(RuntimeError('private connection error'))
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[0], 'error')
        self.assertEqual(result[1], [dict(role='user', text='exact words ')])
        self.assertEqual(self.client.connect_calls, 1)
        self.assertNotIn('private connection error', str(self.ui_updates))

    async def test_bad_pcm_fails_closed(self):
        await self.start()
        await self.send(dict(type='session.output_audio.delta', delta='not base64'))
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[0], 'error')
        self.assertEqual(self.audio.queued, [])

    async def test_silent_pcm_does_not_keep_speaking_or_defeat_idle_timeout(self):
        await self.start(idle_timeout=.12)
        for _ in range(12):
            if self.session.done():
                break
            await self.send(dict(type='session.output_audio.delta', delta=base64.b64encode(bytes(960)).decode()))
            await self.audio.input.put(SimpleNamespace(pcm16=bytes(960)))
            await asyncio.sleep(.01)
        result = await asyncio.wait_for(self.session, 1)
        self.assertEqual(result[0], 'sleep')
        self.assertTrue(self.audio.queued)
        self.assertFalse(any(fields.get('mode') == 'speaking' for fields, _ in self.ui_updates))

    async def test_audible_input_keeps_session_open_without_stopping_duplex_audio(self):
        await self.start(idle_timeout=.12)
        for _ in range(6):
            await self.audio.input.put(SimpleNamespace(pcm16=b'\x00\x04'*480))
            await asyncio.sleep(.04)
            self.assertFalse(self.session.done())
        self.assertEqual(len(self.client.audio), 6)
        await self.send(dict(type='session.output_audio.delta', delta=base64.b64encode(b'\x00\x04'*2400).decode()))
        await until(lambda:any(fields.get('mode') == 'speaking' for fields, _ in self.ui_updates))
        await self.finish()

    async def test_connect_and_audio_start_failures_always_release_resources(self):
        for where in ('connect', 'start'):
            with self.subTest(where=where):
                client, audio = FakeClient(), FakeAudio()
                setattr(client if where == 'connect' else audio, where,
                        AsyncMock(side_effect=RuntimeError('private startup error')))
                result = await run_live_session(client, audio, 60)
                self.assertEqual(result[:2], ('error', []))
                self.assertTrue(audio.stopped)
                self.assertEqual(client.close_calls, 1)

    async def test_runtime_exception_returns_original_turns_and_releases_resources(self):
        gesture = SimpleNamespace(start=Mock(), take_stop=Mock(return_value=False), close=Mock())
        await self.start(gesture_input=gesture)
        await self.send(transcript('user', ' original\n', 0, 1, 'runtime-text'))
        gesture.take_stop.side_effect = RuntimeError('private device error')
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[:2], ('error', [dict(role='user', text=' original\n')]))
        self.assertTrue(self.audio.stopped)
        self.assertEqual(self.client.close_calls, 1)
        self.assertNotIn('private device error', str(self.ui_updates))

    async def test_cleanup_exceptions_do_not_lose_collected_turns(self):
        await self.start()
        await self.send(transcript('user', 'before ', 0, 1, 'cleanup-text'))
        self.client.final_events = [transcript('user', 'after', 2, 3, 'cleanup-final')]
        stop, close = self.audio.stop, self.client.close
        async def bad_stop():
            await stop()
            raise RuntimeError('private audio error')
        async def bad_close():
            await close()
            raise RuntimeError('private close error')
        self.audio.stop, self.client.close = bad_stop, bad_close
        result = await self.finish()
        self.assertEqual(result[:2], ('error', [dict(role='user', text='before after')]))
        self.assertNotIn('private', str(self.ui_updates))

    async def test_repeated_cancellation_shields_close_and_final_transcript(self):
        self.client.close_gate = asyncio.Event()
        await self.start()
        self.client.final_events = [transcript('user', 'last exact ', 0, 1, 'cancel-last')]
        self.session.cancel()
        await self.client.close_entered.wait()
        self.session.cancel()
        await asyncio.sleep(.02)
        self.assertFalse(self.session.done())
        self.assertTrue(self.audio.stopped)
        self.client.close_gate.set()
        with self.assertRaises(asyncio.CancelledError):
            await self.session
        self.assertEqual(self.snapshots[-1], [dict(role='user', text='last exact ')])
        self.assertEqual(self.client.close_calls, 1)

    async def test_nonfinite_and_deep_arguments_never_reach_tool(self):
        with patch.object(live_session.local_tools, 'execute') as execute:
            await self.start()
            await self.send(nested('response.created'), call('infinite', arguments='{"number":1e999}'),
                call('deep', arguments='{"x":'+ '['*40+'0'+']'*40+'}'), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 3)
            execute.assert_not_called()
            await self.finish()

    async def test_final_transcript_consumer_is_not_cancelled_by_short_drain_timeout(self):
        entered, release = asyncio.Event(), asyncio.Event()
        rows_seen = []
        async def callback(rows):
            rows_seen.append(rows)
            if rows:
                entered.set()
                await release.wait()
        self.session = asyncio.create_task(run_live_session(self.client, self.audio, 60,
            session_control=self.controls, on_transcript=callback))
        await until(lambda:self.audio.started)
        self.client.final_events = [transcript('user', 'last ', 0, 1, 'slow-final')]
        await self.controls.put('sleep')
        await entered.wait()
        await asyncio.sleep(1.05)
        self.assertFalse(self.session.done())
        release.set()
        result = await asyncio.wait_for(self.session, 1)
        self.assertEqual(result[1], [dict(role='user', text='last ')])

    async def test_unconfirmed_close_preserves_turns_and_never_reports_normal_completion(self):
        for command, reason in (('sleep', 'error'), ('stop', 'stop')):
            with self.subTest(command=command):
                client, audio, controls = FakeClient(), FakeAudio(), asyncio.Queue()
                notices = []
                close = client.close
                async def unconfirmed_close():
                    await close()
                    return False
                client.close = unconfirmed_close
                client.final_events = [transcript('user', 'final exact ', 0, 1, 'unconfirmed')]
                task = asyncio.create_task(run_live_session(client, audio, 60,
                    session_control=controls, ui=SimpleNamespace(update=lambda **fields:notices.append(fields))))
                await until(lambda:audio.started)
                await controls.put(command)
                result = await asyncio.wait_for(task, 2)
                self.assertEqual(result[:2], (reason, [dict(role='user', text='final exact ')]))
                self.assertTrue(any('종료 확인' in row.get('notice', '') for row in notices))
                self.assertEqual(client.close_calls, 1)


if __name__ == '__main__':
    unittest.main()
