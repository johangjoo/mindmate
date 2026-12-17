"""Offline Live cloned-TTS queue and session checks; no devices or network."""
import asyncio
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
import live_session
from live_session import run_live_session
from live_tts import LiveTTSQueue, LiveTTSError
from tts_client import TTSModelMismatchError
from test_live_session import FakeClient, transcript, until, nested, call


class PlaybackAudio:
    def __init__(self, *, auto=True):
        self.input = asyncio.Queue()
        self.auto = auto
        self.started = self.stopped = False
        self.callback = None
        self.pending_callbacks = 0
        self.buffered = 0.0
        self.drain_until = 0.0
        self.output, self.tags = [], []
        self.play_tasks = set()

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True
        for task in self.play_tasks:
            task.cancel()
        await asyncio.gather(*self.play_tasks, return_exceptions=True)

    async def read_input_chunk(self):
        return await self.input.get()

    def queue_output_audio(self, pcm, *, playback_tag=None):
        self.output.append(pcm)
        self.tags.append(playback_tag)
        self.buffered += len(pcm)/48000
        if self.auto:
            task = asyncio.create_task(self._play(pcm, playback_tag))
            self.play_tasks.add(task)
            task.add_done_callback(self.play_tasks.discard)
        return len(pcm)/48000

    async def _play(self, pcm, tag):
        await asyncio.sleep(.005)
        self.buffered = max(0, self.buffered-len(pcm)/48000)
        if self.callback is not None:
            self.pending_callbacks += 1
            self.callback(tag, time.monotonic())
            self.pending_callbacks -= 1

    def play_all(self):
        self.buffered = 0
        if self.callback is not None:
            for tag in self.tags:
                self.callback(tag, time.monotonic())

    def set_playback_callback(self, callback):
        self.callback = callback

    def has_pending_playback_callback(self):
        return self.pending_callbacks > 0

    def get_buffered_output_duration(self):
        return self.buffered

    def get_output_drain_remaining(self):
        return max(0, self.drain_until-time.monotonic())

    def clear_output_audio(self):
        self.buffered = 0

    def reset_output_tracking(self):
        pass


class FakeTTS:
    def __init__(self):
        self.calls = []
        self.active = self.max_active = 0
        self.gates = {}
        self.closed = 0
        self.pcm = b'\x01\x04'*240
        self.failure = None

    async def stream_pcm(self, text, *, character_id):
        self.calls.append((text, character_id))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if len(self.calls) in self.gates:
                await self.gates[len(self.calls)].wait()
            if self.failure:
                raise self.failure
            yield self.pcm
        finally:
            self.active -= 1
            self.closed += 1


class LiveTTSQueueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.audio, self.tts = PlaybackAudio(), FakeTTS()
        self.queues = []

    def queue(self, **kwargs):
        kwargs.setdefault('partial_seconds', .04)
        kwargs.setdefault('reorder_seconds', .005)
        queue = LiveTTSQueue(self.tts, self.audio, **kwargs)
        self.queues.append(queue)
        queue.start()
        return queue

    async def asyncTearDown(self):
        for queue in self.queues:
            await queue.close()
        await self.audio.stop()

    async def test_sentences_and_last_tail_synthesize_once_in_order_with_one_worker(self):
        queue = self.queue(character_id='care')
        original = '  첫째. 둘째! 마지막 꼬리 '
        queue.feed(original)
        queue.begin_drain()
        await until(lambda:queue.drained)
        self.assertEqual(self.tts.calls, [('첫째', 'care'), ('둘째!', 'care'), ('마지막 꼬리', 'care')])
        self.assertEqual(self.tts.max_active, 1)
        self.assertEqual(queue.completed_chars, len(original))
        self.assertEqual(len(self.audio.output), 3)

    async def test_partial_timer_flushes_without_punctuation_after_latest_delta(self):
        queue = self.queue(partial_seconds=.04)
        for text in ('아직', ' 마침표', ' 없는'):
            queue.feed(text)
            await asyncio.sleep(.015)
        await until(lambda:bool(self.tts.calls))
        queue.feed(' 꼬리')
        queue.begin_drain()
        await until(lambda:queue.drained)
        self.assertEqual(queue.completed_chars, len('아직 마침표 없는 꼬리'))
        self.assertEqual(self.tts.max_active, 1)

    async def test_long_text_is_split_without_losing_characters(self):
        queue = self.queue(max_chars=7)
        original = '가나다라마바사아자차카타파하가나다라마바사아자차'
        queue.feed(original)
        queue.begin_drain()
        await until(lambda:queue.drained)
        self.assertTrue(all(len(text) <= 7 for text, _ in self.tts.calls))
        self.assertEqual(''.join(text for text, _ in self.tts.calls), original)
        self.assertEqual(queue.completed_chars, len(original))

    async def test_text_and_segment_overflow_fail_closed_without_silent_truncation(self):
        for limits, text, code in ((dict(max_chars=10, max_pending_chars=20), '가'*21, 'text_queue_full'),
                                  (dict(max_segments=2), '가!나!다?', 'segment_queue_full')):
            with self.subTest(code=code):
                queue = self.queue(**limits)
                with self.assertRaises(LiveTTSError):
                    queue.feed(text)
                self.assertEqual(queue.error_code, code)
                self.assertTrue(queue.stopped)
                self.assertEqual(queue.outstanding, 0)
        self.assertEqual(self.tts.calls, [])

    async def test_pcm_backpressure_and_device_callback_are_both_required_for_completion(self):
        self.audio.auto = False
        self.audio.buffered = 1.999
        queue = self.queue()
        queue.feed('첫 문장.')
        queue.begin_drain()
        await until(lambda:bool(self.tts.calls))
        await asyncio.sleep(.025)
        self.assertEqual(self.audio.output, [])
        self.audio.buffered = 0
        await until(lambda:bool(self.audio.output))
        self.assertEqual(queue.completed_chars, 0)
        self.audio.pending_callbacks = 1
        self.audio.play_all()
        await asyncio.sleep(.025)
        self.assertEqual(queue.completed_chars, 0)
        self.audio.pending_callbacks = 0
        await until(lambda:queue.drained)
        self.assertEqual(queue.completed_chars, len('첫 문장.'))

    async def test_missing_playback_confirmation_never_commits_assistant_text(self):
        self.audio.auto = False
        queue = self.queue()
        queue.feed('들리지 않은 문장.')
        queue.begin_drain()
        await until(lambda:bool(self.audio.output))
        self.audio.buffered = 0
        await until(lambda:bool(queue.error_code))
        self.assertEqual(queue.error_code, 'playback_unconfirmed')
        self.assertEqual(queue.completed_chars, 0)

    async def test_final_scheduled_device_block_must_finish_before_sentence_commit(self):
        self.audio.auto = False
        queue = self.queue()
        queue.feed('마지막 장치 블록.')
        queue.begin_drain()
        await until(lambda:bool(self.audio.output))
        self.audio.drain_until = time.monotonic()+.06
        self.audio.play_all()
        await asyncio.sleep(.02)
        self.assertEqual(queue.completed_chars, 0)
        self.assertFalse(queue.drained)
        await until(lambda:queue.drained)
        self.assertEqual(queue.completed_chars, len('마지막 장치 블록.'))

    async def test_full_synthesis_and_playback_wall_deadline_is_bounded(self):
        self.tts.gates[1] = asyncio.Event()
        queue = self.queue(synthesis_timeout=.04)
        queue.feed('기다리는 문장.')
        queue.begin_drain()
        await until(lambda:bool(queue.error_code))
        self.assertTrue(queue.stopped)
        self.assertEqual(queue.completed_chars, 0)
        self.assertEqual(self.tts.active, 0)

    async def test_stalled_playback_also_expires_the_wall_deadline(self):
        self.audio.auto = False
        queue = self.queue(synthesis_timeout=.05)
        queue.feed('재생 대기 문장.')
        queue.begin_drain()
        await until(lambda:bool(self.audio.output))
        await until(lambda:bool(queue.error_code))
        self.assertTrue(queue.stopped)
        self.assertEqual(queue.completed_chars, 0)
        self.assertEqual(self.audio.buffered, 0)

    async def test_abort_discards_cancellation_resistant_late_pcm(self):
        entered = asyncio.Event()
        async def stream(text, *, character_id):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                yield b'\x01\x04'*20
        self.tts.stream_pcm = stream
        queue = self.queue()
        queue.feed('취소할 문장.')
        await entered.wait()
        queue.abort()
        await queue.close()
        self.assertEqual(self.audio.output, [])
        self.assertEqual(queue.completed_chars, 0)

    async def test_capture_timestamps_block_only_actual_playback_and_echo(self):
        self.tts.gates[1] = asyncio.Event()
        queue = self.queue()
        queue.feed('첫 문장.')
        await until(lambda:bool(self.tts.calls))
        captured_before = time.time()
        self.assertFalse(queue.should_zero_input(captured_before, 480))
        self.tts.gates[1].set()
        await until(lambda:queue.completed_chars > 0)
        begin, end = queue.echo_intervals[-1]
        self.assertGreaterEqual(end-begin, .599999)
        self.assertFalse(queue.should_zero_input(begin-.1, 480))
        self.assertTrue(queue.should_zero_input(begin+.01, 480))
        self.assertTrue(queue.should_zero_input(end-.01, 480))
        self.assertFalse(queue.should_zero_input(end+.1, 480))

    async def test_model_mismatch_has_fixed_error_without_remote_detail(self):
        self.tts.failure = TTSModelMismatchError('private remote value')
        queue = self.queue()
        queue.feed('문장.')
        await until(lambda:bool(queue.error_code))
        self.assertEqual(queue.error_code, 'model_mismatch')
        self.assertEqual(queue.completed_chars, 0)

    async def test_decimal_period_waits_for_lookahead_and_latest_delta_quiet(self):
        queue = self.queue(partial_seconds=.08, reorder_seconds=0)
        queue.feed('3.', event_id='number', start_ms=0, end_ms=10)
        await asyncio.sleep(.055)
        self.assertEqual(self.tts.calls, [])
        queue.feed('5입니다.', event_id='fraction', start_ms=10, end_ms=20)
        await asyncio.sleep(.055)
        self.assertEqual(self.tts.calls, [])
        await until(lambda:queue.completed_chars == len('3.5입니다.'))
        self.assertEqual(self.tts.calls, [('삼점오입니다', 'study')])
        self.assertEqual(queue.completed_fragments, {'number':2, 'fraction':len('5입니다.')})

    async def test_not_yet_emitted_fragments_are_reordered_by_time_and_stable_arrival(self):
        queue = self.queue(reorder_seconds=.05)
        queue.feed('둘째. ', event_id='later', start_ms=20, end_ms=30)
        await asyncio.sleep(.01)
        queue.feed('첫째. ', event_id='earlier', start_ms=0, end_ms=10)
        queue.feed('반복! ', event_id='tie-a', start_ms=40, end_ms=50)
        queue.feed('반복! ', event_id='tie-b', start_ms=40, end_ms=50)
        await until(lambda:queue.drained)
        self.assertEqual([text for text, _ in self.tts.calls], ['첫째', '둘째', '반복!', '반복!'])
        self.assertEqual(queue.completed_fragments, {'earlier':4, 'later':4, 'tie-a':4, 'tie-b':4})

    async def test_queued_fragments_can_reorder_behind_active_sentence(self):
        self.tts.gates[1] = asyncio.Event()
        queue = self.queue()
        queue.feed('처음! ', event_id='first', start_ms=0, end_ms=5)
        await until(lambda:len(self.tts.calls) == 1)
        queue.feed('마지막! ', event_id='last', start_ms=30, end_ms=40)
        queue.feed('중간! ', event_id='middle', start_ms=10, end_ms=20)
        self.tts.gates[1].set()
        await until(lambda:queue.drained)
        self.assertEqual([text for text, _ in self.tts.calls], ['처음!', '중간!', '마지막!'])

    async def test_late_fragment_before_emitted_boundary_fails_without_replay(self):
        queue = self.queue()
        queue.feed('이미 재생! ', event_id='heard', start_ms=20, end_ms=30)
        await until(lambda:queue.drained)
        with self.assertRaisesRegex(LiveTTSError, '^late_transcript$'):
            queue.feed('늦은 과거! ', event_id='late', start_ms=0, end_ms=10)
        self.assertTrue(queue.stopped)
        self.assertEqual([text for text, _ in self.tts.calls], ['이미 재생!'])
        self.assertEqual(queue.completed_fragments, {'heard':len('이미 재생! ')})

    async def test_normalization_changes_only_speech_request_and_preserves_raw_offsets(self):
        queue = self.queue()
        raw = ' [학습도우미] 가격은 3.5원입니다. '
        queue.feed(raw, event_id='raw', start_ms=0, end_ms=10)
        await until(lambda:queue.drained)
        self.assertEqual(self.tts.calls, [('가격은 삼점오원입니다', 'study')])
        self.assertEqual(queue.completed_fragments, {'raw':len(raw)})

    async def test_close_is_bounded_when_iterator_cleanup_ignores_cancellation(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def stream(text, *, character_id):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                yield b'\x01\x04'*20
        self.tts.stream_pcm = stream
        queue = self.queue(close_timeout=.03)
        queue.feed('취소!')
        await entered.wait()
        began = time.monotonic()
        try:
            self.assertFalse(await queue.close())
            self.assertLess(time.monotonic()-began, .15)
            self.assertEqual(queue.error_code, 'close_timeout')
            self.assertEqual(queue.completed_fragments, {})
            self.assertEqual(self.audio.output, [])
        finally:
            release.set()
            await asyncio.wait_for(queue.task, 1)
        self.assertEqual(self.audio.output, [])


class LiveTTSSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, self.audio, self.tts = FakeClient(), PlaybackAudio(), FakeTTS()
        self.controls = asyncio.Queue()
        self.snapshots, self.ui_updates = [], []
        self.ui = SimpleNamespace(update=lambda **row:self.ui_updates.append((row, self.audio.stopped)))
        self.task = None

    async def start(self, *, idle=60, **kwargs):
        self.task = asyncio.create_task(run_live_session(self.client, self.audio, idle,
            tts_client=self.tts, session_control=self.controls, ui=self.ui,
            on_transcript=lambda rows:self.snapshots.append(rows), **kwargs))
        await until(lambda:self.audio.started)

    async def feed(self, *events):
        for event in events:
            self.client.events.put_nowait(event)
        await asyncio.sleep(.015)

    async def end(self, command='stop'):
        self.controls.put_nowait(command)
        return await asyncio.wait_for(self.task, 2)

    async def asyncTearDown(self):
        if self.task is not None and not self.task.done():
            await self.end()
        await self.audio.stop()

    async def test_native_audio_has_no_playback_state_or_activity_effect_in_cloned_mode(self):
        await self.start(idle=.12)
        for _ in range(12):
            if self.task.done():
                break
            await self.feed(dict(type='session.output_audio.delta', delta='not even valid PCM'))
        result = await asyncio.wait_for(self.task, 1)
        self.assertEqual(result[0], 'sleep')
        self.assertEqual(self.audio.output, [])
        self.assertFalse(any(row.get('mode') == 'speaking' for row, _ in self.ui_updates))

    async def test_stop_keeps_full_ui_text_but_saves_only_completed_sentence_and_exact_user(self):
        self.tts.gates[2] = asyncio.Event()
        await self.start()
        output = transcript('assistant', '  첫째. 둘째! 마지막 꼬리 ', 10, 20, 'assistant')
        await self.feed(transcript('user', ' 원문\n', 0, 5, 'user'), output, output)
        await until(lambda:len(self.tts.calls) == 2)
        self.client.final_events = [transcript('user', ' 마지막 입력 ', 30, 40, 'late-user')]
        result = await self.end()
        self.assertEqual(result[0], 'stop')
        self.assertEqual(result[1], [dict(role='user', text=' 원문\n'),
            dict(role='assistant', text='  첫째. '), dict(role='user', text=' 마지막 입력 ')])
        self.assertEqual(self.snapshots[-1][1]['text'], output['delta'])
        self.assertEqual([text for text, _ in self.tts.calls], ['첫째', '둘째!'])
        self.assertEqual(self.audio.buffered, 0)

    async def test_natural_idle_flushes_tail_and_waits_for_actual_playback_before_audio_stop(self):
        await self.start(idle=.05)
        await self.feed(transcript('assistant', ' 마지막 꼬리 ', 0, 1, 'tail'))
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result[:2], ('sleep', [dict(role='assistant', text=' 마지막 꼬리 ')]))
        self.assertEqual(self.tts.calls, [('마지막 꼬리', 'study')])
        self.assertTrue(all(stopped for row, stopped in self.ui_updates if row.get('mode') == 'closing'))

    async def test_natural_tool_end_and_server_close_flush_final_tail_once(self):
        for source in ('tool', 'server'):
            with self.subTest(source=source):
                self.client, self.audio, self.tts = FakeClient(), PlaybackAudio(), FakeTTS()
                self.controls = asyncio.Queue()
                await self.start()
                await self.feed(transcript('assistant', ' 끝 조각 ', 0, 1, source))
                if source == 'tool':
                    with patch.object(live_session.local_tools, 'execute', return_value={'action':'end_session'}), \
                            patch.object(live_session, 'FAREWELL_WAIT_SECONDS', .08):
                        await self.feed(nested('response.created'), call(name='end_session'), nested('response.completed'))
                        result = await asyncio.wait_for(self.task, 2)
                    self.assertEqual([event['type'] for event in self.client.sent],
                                     ['response.item.create', 'response.create'])
                else:
                    await self.feed(dict(type='session.closed'))
                    result = await asyncio.wait_for(self.task, 2)
                self.assertEqual(result[:2], ('sleep', [dict(role='assistant', text=' 끝 조각 ')]))
                self.assertEqual(self.tts.calls, [('끝 조각', 'study')])

    async def test_repeated_words_are_spoken_twice_when_event_ids_differ(self):
        await self.start(idle=.08)
        event = transcript('assistant', '반복. ', 0, 1, 'first')
        await self.feed(event, event, transcript('assistant', '반복. ', 2, 3, 'second'))
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result[1], [dict(role='assistant', text='반복. 반복. ')])
        self.assertEqual(self.tts.calls, [('반복', 'study'), ('반복', 'study')])

    async def test_stop_before_pending_playback_callback_settles_excludes_sentence(self):
        self.audio.auto = False
        await self.start()
        await self.feed(transcript('assistant', '끝 문장.', 0, 1, 'pending-callback'))
        await until(lambda:bool(self.audio.output))
        self.audio.pending_callbacks = 1
        self.audio.play_all()
        result = await self.end()
        self.assertEqual(result[:2], ('stop', []))
        self.assertEqual(self.snapshots[-1], [dict(role='assistant', text='끝 문장.')])
        self.audio.pending_callbacks = 0

    async def test_stop_during_last_device_block_excludes_partial_sentence(self):
        self.audio.auto = False
        await self.start()
        await self.feed(transcript('assistant', '아직 장치에서 재생 중.', 0, 1, 'device-tail'))
        await until(lambda:bool(self.audio.output))
        self.audio.drain_until = time.monotonic()+1
        self.audio.play_all()
        self.assertEqual(self.audio.buffered, 0)
        self.assertFalse(self.audio.has_pending_playback_callback())
        await until(lambda:any(row.get('mode') == 'speaking' for row, _ in self.ui_updates))
        result = await self.end()
        self.assertEqual(result[:2], ('stop', []))
        self.assertEqual(self.snapshots[-1], [dict(role='assistant', text='아직 장치에서 재생 중.')])

    async def test_manual_end_does_not_flush_an_unplayed_partial(self):
        await self.start()
        await self.feed(transcript('assistant', ' 아직 준비중 ', 0, 1, 'partial'))
        result = await self.end('end')
        self.assertEqual(result[:2], ('sleep', []))
        self.assertEqual(self.tts.calls, [])
        self.assertEqual(self.snapshots[-1], [dict(role='assistant', text=' 아직 준비중 ')])

    async def test_stop_and_gesture_remain_active_during_natural_drain(self):
        for source in ('control', 'gesture'):
            with self.subTest(source=source):
                self.client, self.audio, self.tts = FakeClient(), PlaybackAudio(), FakeTTS()
                self.controls = asyncio.Queue()
                self.tts.gates[1] = asyncio.Event()
                gesture = SimpleNamespace(start=Mock(), take_stop=Mock(return_value=False))
                await self.start(idle=.05, gesture_input=gesture)
                await self.feed(transcript('assistant', '끝 조각', 0, 1, source))
                await until(lambda:len(self.tts.calls) == 1)
                self.assertFalse(self.audio.stopped)
                if source == 'control':
                    self.controls.put_nowait('stop')
                else:
                    gesture.take_stop.return_value = True
                result = await asyncio.wait_for(self.task, 1)
                self.assertEqual(result[:2], ('stop', []))
                self.assertTrue(self.audio.stopped)
                self.assertEqual(self.audio.output, [])

    async def test_echo_is_same_length_zero_pcm_and_does_not_refresh_idle(self):
        with patch.object(LiveTTSQueue, 'should_zero_input', return_value=True):
            await self.start(idle=.12)
            for _ in range(8):
                if self.task.done():
                    break
                self.audio.input.put_nowait(SimpleNamespace(pcm16=b'\x00\x04'*480, captured_at=time.time()))
                await asyncio.sleep(.025)
            result = await asyncio.wait_for(self.task, 1)
        self.assertEqual(result[0], 'sleep')
        self.assertTrue(self.client.audio)
        self.assertTrue(all(pcm == bytes(960) for pcm in self.client.audio))

    async def test_overflow_closes_with_error_while_preserving_original_ui_and_user(self):
        await self.start()
        await self.feed(transcript('user', 'keep exact ', 0, 1, 'u'),
                        transcript('assistant', '가'*8193, 2, 3, 'overflow'))
        result = await asyncio.wait_for(self.task, 1)
        self.assertEqual(result[:2], ('error', [dict(role='user', text='keep exact ')]))
        self.assertEqual(len(self.snapshots[-1][1]['text']), 8193)
        self.assertEqual(self.audio.output, [])

    async def test_idle_waits_for_pending_synthesis_and_restarts_after_completed_playback(self):
        self.tts.gates[1] = asyncio.Event()
        await self.start(idle=.12)
        await self.feed(transcript('assistant', '첫 문장! ', 0, 10, 'first-busy'))
        await until(lambda:len(self.tts.calls) == 1)
        await asyncio.sleep(.16)
        self.assertFalse(self.task.done())
        await self.feed(transcript('assistant', '다음 문장! ', 20, 30, 'next-busy'))
        self.assertEqual(self.snapshots[-1], [dict(role='assistant', text='첫 문장! 다음 문장! ')])
        self.tts.gates[1].set()
        await until(lambda:len(self.tts.calls) == 2 and self.tts.active == 0 and self.audio.buffered == 0)
        await asyncio.sleep(.04)
        self.assertFalse(self.task.done())
        result = await asyncio.wait_for(self.task, 1)
        self.assertEqual(result[:2], ('sleep', [dict(role='assistant', text='첫 문장! 다음 문장! ')]))

    async def test_timestamp_reorder_and_normalization_keep_exact_saved_raw_event_mapping(self):
        await self.start(idle=.12)
        first, last = ' [학습도우미] 가격은 3.', '5원입니다. '
        await self.feed(transcript('assistant', last, 10, 20, 'later-arrived-first'),
                        transcript('assistant', first, 0, 10, 'earlier-arrived-last'))
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(self.tts.calls, [('가격은 삼점오원입니다', 'study')])
        self.assertEqual(result[1], [dict(role='assistant', text=first+last)])
        self.assertEqual(self.snapshots[-1], result[1])

    async def test_timestamp_older_than_emitted_boundary_errors_and_does_not_save_unspoken_late_text(self):
        await self.start()
        await self.feed(transcript('user', ' 원문\n', 0, 1, 'user-kept'),
                        transcript('assistant', '이미 재생! ', 20, 30, 'heard-late-time'))
        await until(lambda:self.tts.calls and self.tts.active == 0 and self.audio.buffered == 0)
        await asyncio.sleep(.025)
        await self.feed(transcript('assistant', '늦은 과거! ', 10, 15, 'unspoken-old-time'))
        result = await asyncio.wait_for(self.task, 1)
        self.assertEqual(result[:2], ('error', [dict(role='user', text=' 원문\n'),
            dict(role='assistant', text='이미 재생! ')]))
        self.assertEqual([text for text, _ in self.tts.calls], ['이미 재생!'])
        self.assertEqual(self.snapshots[-1][1]['text'], '늦은 과거! 이미 재생! ')

    async def test_end_tool_waits_for_following_farewell_and_quiet_tail_before_close(self):
        sent_at = []
        original_send = self.client.send_event
        async def fast_farewell(event):
            await original_send(event)
            if event['type'] == 'response.create':
                sent_at.append(time.monotonic())
                await asyncio.sleep(.06)
                self.assertFalse(self.task.done())
                self.assertEqual(self.client.close_calls, 0)
                await self.feed(transcript('assistant', '잘 ', 0, 10, 'goodbye-first'))
                await asyncio.sleep(.02)
                await self.feed(transcript('assistant', '가요.', 10, 20, 'goodbye-last'))
        self.client.send_event = fast_farewell
        with patch.object(live_session, 'FAREWELL_WAIT_SECONDS', .6), \
                patch.object(live_session, 'FAREWELL_QUIET_SECONDS', .04), \
                patch.object(live_session.local_tools, 'execute', return_value={'action':'end_session'}):
            await self.start(idle=.02)
            await self.feed(nested('response.created'), call(name='end_session'), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 2)
            result = await asyncio.wait_for(self.task, 1)
        self.assertLess(time.monotonic()-sent_at[0], .4)
        self.assertEqual(result[:2], ('sleep', [dict(role='assistant', text='잘 가요.')]))
        self.assertEqual(self.tts.calls, [('잘 가요', 'study')])
        self.assertEqual(self.client.close_calls, 1)

    async def test_stop_remains_immediate_while_waiting_for_farewell(self):
        with patch.object(live_session, 'FAREWELL_WAIT_SECONDS', 10), \
                patch.object(live_session.local_tools, 'execute', return_value={'action':'end_session'}):
            await self.start(idle=.02)
            await self.feed(nested('response.created'), call(name='end_session'), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 2)
            began = time.monotonic()
            result = await self.end()
        self.assertLess(time.monotonic()-began, .3)
        self.assertEqual(result[:2], ('stop', []))
        self.assertEqual(self.tts.calls, [])

    async def test_farewell_drain_uses_the_existing_whole_work_deadline(self):
        captured = []
        def queue(client, audio, **kwargs):
            value = LiveTTSQueue(client, audio, synthesis_timeout=.22, reorder_seconds=0, **kwargs)
            captured.append(value)
            return value
        self.tts.gates[1] = asyncio.Event()
        with patch.object(live_session, 'LiveTTSQueue', side_effect=queue), \
                patch.object(live_session, 'FAREWELL_QUIET_SECONDS', .03), \
                patch.object(live_session.local_tools, 'execute', return_value={'action':'end_session'}):
            await self.start(idle=.02)
            await self.feed(transcript('assistant', '진행 중! ', 0, 1, 'work'))
            await until(lambda:len(self.tts.calls) == 1)
            await self.feed(nested('response.created'), call(name='end_session'), nested('response.completed'))
            await until(lambda:len(self.client.sent) == 2)
            await self.feed(transcript('assistant', '작별!', 2, 3, 'deadline-goodbye'))
            result = await asyncio.wait_for(self.task, 1)
        self.assertEqual(result[:2], ('error', []))
        self.assertLess(time.monotonic()-captured[0].work_started, .6)
        self.assertTrue(self.audio.stopped)


if __name__ == '__main__':
    unittest.main()
