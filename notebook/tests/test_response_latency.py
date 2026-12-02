import asyncio
import base64
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from audio.sounddevice_io import SoundDeviceAudioIO
from console_session import run_console_session
from pc_test_app.backend import Desk, ObservedTTS
from pc_test_app.response_latency import ResponseLatency
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError
from realtime_client import RealtimeClient, RealtimeClientOptions
from test_gesture_session import FakeAudio, FakeClient, until


class LatencyTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.m = ResponseLatency('realtime_audio', 'test-model', clock=lambda: self.now)

    def turn(self, item='u1', rid='r1'):
        self.m.speech_started(item)
        self.m.speech_stopped(item)
        row = self.m.transcript_turn(item)
        metadata = self.m.metadata(row)
        self.m.created(rid, metadata)
        return self.m.tag(rid, 'realtime_audio', 'test-model')

    def test_first_callback_only_and_duplicate_events_do_not_restart_clock(self):
        tag = self.turn()
        self.now = 20
        self.m.speech_started('u1')
        self.m.speech_stopped('u1')
        self.m.created('r1', {})
        self.m.played(tag, 12.345)
        self.m.played(tag, 13)
        self.assertAlmostEqual(self.m.snapshot()['current']['seconds'], 2.345)
        self.assertEqual(len(self.m.history), 1)

    def test_new_turn_rejects_old_response_and_old_transcription(self):
        tag = self.turn()
        self.now = 20
        tag2 = self.turn('u2', 'r2')
        self.m.speech_stopped('u1')
        self.assertIsNone(self.m.transcript_turn('u1'))
        self.m.played(tag, 21)
        self.assertEqual(len(self.m.history), 0)
        self.m.played(tag2, 22)
        self.assertEqual(self.m.history[0]['seconds'], 2)

    def test_late_created_bound_to_old_request_never_steals_new_turn(self):
        self.m.speech_stopped('old')
        old = self.m.metadata(self.m.transcript_turn('old'))
        self.m.speech_stopped('new')
        new = self.m.metadata(self.m.transcript_turn('new'))
        self.m.created('old-response', old)
        self.assertIsNone(self.m.tag('old-response', 'realtime_audio', 'test-model'))
        self.m.created('new-response', new)
        self.assertIsNotNone(self.m.tag('new-response', 'realtime_audio', 'test-model'))

    def test_unknown_greeting_reminder_and_consumed_metadata_cannot_bind(self):
        self.turn()
        for rid, metadata in [('greeting', self.m.metadata(None)), ('reminder', {'mindmate_reminder':'yes'}),
                              ('unknown', {}), ('invalid', {'mindmate_latency':'old-session'})]:
            self.m.created(rid, metadata)
            self.assertIsNone(self.m.tag(rid, 'realtime_audio', 'test-model'))

    def test_stop_and_session_close_drop_delayed_callbacks(self):
        tag = self.turn()
        self.m.invalidate()
        self.m.played(tag, 12)
        self.assertEqual(self.m.snapshot()['current']['status'], 'cancelled')
        tag = self.turn('u2', 'r2')
        self.m.close()
        self.m.played(tag, 14)
        self.assertFalse(self.m.history)
        other = ResponseLatency()
        other.played(tag, 14)
        self.assertIsNone(other.current)

    def test_no_audio_and_error_are_not_zero(self):
        self.turn()
        self.m.response_done('r1')
        self.m.settle(busy=True)
        self.assertEqual(self.m.current['status'], 'waiting')
        self.m.settle(busy=False)
        self.assertEqual(self.m.current['status'], 'no_audio')
        self.assertIsNone(self.m.current['seconds'])
        self.turn('u2', 'r2')
        self.m.response_done('r2', failed=True)
        self.assertEqual(self.m.current['status'], 'error')

    def test_tool_followup_keeps_original_end_and_measures_only_once(self):
        self.turn()
        self.m.response_done('r1', continuing=True)
        self.m.settle(busy=False)
        self.now = 30
        self.m.created('tool-followup', self.m.metadata(self.m.response_turn('r1')))
        tag = self.m.tag('tool-followup', 'cosyvoice_tts', 'qwen-1.7b')
        self.m.played(tag, 35)
        self.assertEqual(self.m.history[0]['seconds'], 25)
        self.assertEqual(self.m.history[0]['model'], 'qwen-1.7b')

    def test_history_bounded_and_no_raw_monotonic_ids_or_text_exposed(self):
        for n in range(100):
            tag = self.turn(f'u{n}', f'r{n}')
            self.m.played(tag, self.now + 1)
            self.now += 2
        snapshot = self.m.snapshot()
        self.assertEqual(len(snapshot['recent']), 5)
        self.assertLessEqual(len(self.m.items), 64)
        self.assertLessEqual(len(self.m.responses), 64)
        self.assertLessEqual(len(self.m.tags), 64)
        self.assertNotIn('ended_at', str(snapshot))
        self.assertNotIn('response_id', str(snapshot))

    def test_invalid_timestamps_and_missing_speech_boundary_never_guess(self):
        self.assertIsNone(self.m.transcript_turn('unknown'))
        self.m.speech_started('u1')
        self.assertIsNone(self.m.transcript_turn('u1'))
        self.assertEqual(self.m.current['status'], 'unavailable')
        tag = self.turn('u2', 'r2')
        self.assertIsNotNone(tag)
        for value in (float('nan'), float('inf'), 9):
            self.m.played(tag, value)
        self.assertFalse(self.m.history)

    def test_request_errors_are_correlated_not_assigned_to_new_turn(self):
        self.m.speech_stopped('old')
        old = self.m.metadata(self.m.transcript_turn('old'))['mindmate_latency']
        self.m.speech_stopped('new')
        new = self.m.metadata(self.m.transcript_turn('new'))['mindmate_latency']
        self.m.request_failed(old)
        self.m.request_failed('unknown')
        self.assertEqual(self.m.current['status'], 'waiting')
        self.m.request_failed(new)
        self.assertEqual(self.m.current['status'], 'error')


class OutputCallbackTests(unittest.TestCase):
    def make_audio(self, rate=24000):
        with patch('audio.sounddevice_io.choose_stream_settings', return_value=(rate,None)), \
             patch('audio.sounddevice_io.sd.RawInputStream'), patch('audio.sounddevice_io.sd.RawOutputStream'):
            audio = SoundDeviceAudioIO()
        self.calls = []
        self.pending = []
        audio._loop = Mock()
        audio._loop.call_soon_threadsafe.side_effect = lambda *args: self.pending.append(args)
        audio.set_playback_callback(lambda tag, at: self.calls.append((tag,at)))
        return audio

    def flush_callbacks(self):
        for fn, *args in self.pending:
            fn(*args)
        self.pending.clear()

    def output(self, audio, size, at):
        out = bytearray(size)
        with patch('audio.sounddevice_io.time.monotonic', return_value=at):
            audio._on_output(out, size//2, None, False)
        return bytes(out)

    def test_queue_not_playback_silence_and_callback_dispatch_delay(self):
        audio = self.make_audio()
        audio.queue_output_audio(b'\x00'*4+b'\x01\x00'*2, playback_tag='turn')
        self.assertEqual(self.calls, [])
        self.assertEqual(self.output(audio,4,11), b'\x00'*4)
        self.assertEqual(self.pending, [])
        self.assertEqual(self.output(audio,4,12), b'\x01\x00'*2)
        self.assertTrue(audio.has_pending_playback_callback())
        self.assertEqual(self.calls, [])
        self.flush_callbacks()
        self.assertEqual(self.calls, [('turn',12)])
        self.assertFalse(audio.has_pending_playback_callback())

    def test_spans_cross_blocks_and_untagged_reminder_never_inherits_tag(self):
        audio = self.make_audio()
        audio.queue_output_audio(b'\x01\x00'*3, playback_tag='old')
        audio.queue_output_audio(b'\x02\x00'*2)
        audio.queue_output_audio(b'\x03\x00'*2, playback_tag='new')
        self.output(audio,4,11)
        self.output(audio,8,12)
        self.output(audio,4,13)
        self.flush_callbacks()
        self.assertEqual(set(self.calls), {('old',11),('old',12),('new',12),('new',13)})
        self.assertFalse(audio._playback_spans)

    def test_clear_discards_tags_and_reset_tracking_preserves_queued_identity(self):
        audio = self.make_audio()
        audio.queue_output_audio(b'\x01\x00', playback_tag='old')
        audio.clear_output_audio()
        audio.queue_output_audio(b'\x02\x00', playback_tag='new')
        audio.reset_output_tracking()
        self.output(audio,4,15)
        self.flush_callbacks()
        self.assertEqual(self.calls, [('new',15)])

    def test_resampled_lengths_and_silent_underflow(self):
        audio = self.make_audio(48000)
        audio.queue_output_audio(b'\x00\x10'*8, playback_tag='resampled')
        self.assertEqual(sum(n for n,_ in audio._playback_spans), len(audio._playback_buffer))
        self.output(audio,100,15)
        self.output(audio,100,16)
        self.flush_callbacks()
        self.assertEqual(self.calls, [('resampled',15)])


class TaggedAudio(FakeAudio):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.callback = None

    def set_playback_callback(self, callback):
        self.callback = callback

    def has_pending_playback_callback(self):
        return False

    def queue_output_audio(self, data, *, playback_tag=None):
        self.tags.append(playback_tag)
        return super().queue_output_audio(data)


class ConversationLatencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, self.audio, self.desk = FakeClient(), TaggedAudio(), Desk()
        self.m = ResponseLatency('realtime_audio', 'test-model')
        self.task = None
        self.console_patch = patch('console_session.poll_console_command', return_value=None)
        self.console_patch.start()

    async def asyncTearDown(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.console_patch.stop()

    async def start(self, tts=None, **kwargs):
        self.task = asyncio.create_task(run_console_session(self.client,self.audio,60,False,
            tts_client=tts, ui=self.desk.ui, gesture_input=self.desk.gesture,
            shared_gesture=True, response_latency=self.m, **kwargs))
        await until(lambda: self.audio.callback is not None)

    async def user(self, uid):
        calls = self.client.create_response.await_count
        for event in ({'type':'input_audio_buffer.speech_started','item_id':uid},
                      {'type':'input_audio_buffer.speech_stopped','item_id':uid},
                      {'type':'conversation.item.input_audio_transcription.completed','item_id':uid,'transcript':'question '+uid}):
            await self.client.events.put(event)
        await until(lambda: self.client.create_response.await_count > calls)
        return self.client.create_response.call_args.kwargs['metadata']

    async def reply(self, rid, metadata, *, text=False):
        await self.client.events.put({'type':'response.created','response':{'id':rid,'metadata':metadata}})
        if text:
            await self.client.events.put({'type':'response.output_text.done','response_id':rid,'text':'test spoken reply'})
        else:
            await self.client.events.put({'type':'response.output_audio.delta','response_id':rid,'item_id':'i'+rid,
                                         'delta':base64.b64encode(b'\x01\x00'*4).decode()})
        await self.client.events.put({'type':'response.done','response':{'id':rid,'output':[]}})

    async def test_direct_two_turns_first_callback_only_and_late_audio(self):
        await self.start()
        meta = await self.user('u1')
        await self.reply('r1', meta)
        await until(lambda: len(self.audio.tags)==1)
        self.assertIsNone(self.m.current['seconds'])
        tag = self.audio.tags[0]
        ended = self.m.current['ended_at']
        self.audio.callback(tag, ended+2)
        self.audio.callback(tag, ended+3)
        self.assertEqual(self.m.history[0]['seconds'], 2)
        self.audio.buffered = 0
        meta = await self.user('u2')
        self.audio.callback(tag, time.monotonic()+5)
        self.assertIsNone(self.m.current['seconds'])
        await self.reply('r2', meta)
        await until(lambda: len(self.audio.tags)==2)
        self.audio.callback(self.audio.tags[-1], self.m.current['ended_at']+4)
        self.assertEqual([r['seconds'] for r in self.m.history], [4,2])
        self.assertEqual(self.m.history[0]['mode'], 'realtime_audio')

    async def test_tts_pinned_model_split_chunks_next_turn_and_old_callback(self):
        calls=[]
        async def stream(tts, text, character_id='study'):
            calls.append(tts.tts_model)
            if len(calls)==1:
                self.desk.voice_settings.save('qwen-1.7b')
            yield b'\x01\x00'
        tts = ObservedTTS(CosyVoiceTTSClient('https://example.test'),self.desk)
        with patch.object(CosyVoiceTTSClient,'stream_pcm',stream), \
             patch('console_session.split_spoken_tts_text',side_effect=lambda text,**kw:[text+'1',text+'2']):
            await self.start(tts)
            await self.reply('r1', await self.user('u1'), text=True)
            await until(lambda: len(self.audio.tags)==2)
            tag = self.audio.tags[0]
            self.audio.callback(tag,self.m.current['ended_at']+3)
            self.assertEqual(self.m.history[0]['model'],'cosyvoice')
            self.audio.buffered=0
            await self.reply('r2', await self.user('u2'), text=True)
            await until(lambda: len(self.audio.tags)==4)
            self.audio.callback(tag,self.m.current['ended_at']+4)
            self.assertIsNone(self.m.current['seconds'])
            self.audio.callback(self.audio.tags[-1],self.m.current['ended_at']+5)
            self.assertEqual(self.m.history[0]['model'],'qwen-1.7b')
            self.assertEqual(calls,['cosyvoice','cosyvoice','qwen-1.7b','qwen-1.7b'])
            self.client.connect.assert_awaited_once()

    async def test_stop_before_callback_and_session_close_do_not_count(self):
        await self.start()
        await self.reply('r1', await self.user('u1'))
        await until(lambda: len(self.audio.tags)==1)
        tag, callback = self.audio.tags[0], self.audio.callback
        self.desk.gesture.press()
        await until(lambda: self.m.current['status']=='cancelled')
        callback(tag,self.m.current['ended_at']+2)
        self.assertFalse(self.m.history)
        self.task.cancel()
        await asyncio.gather(self.task,return_exceptions=True)
        callback(tag,time.monotonic()+10)
        self.assertFalse(self.m.history)
        self.assertIsNone(self.audio.callback)

    async def test_tts_model_error_no_fabricated_zero(self):
        async def stream(tts,text,**kw):
            raise TTSModelMismatchError('test mismatch')
            yield b''
        tts=ObservedTTS(CosyVoiceTTSClient('https://example.test'),self.desk)
        with patch.object(CosyVoiceTTSClient,'stream_pcm',stream):
            await self.start(tts)
            await self.reply('r1',await self.user('u1'),text=True)
            await until(lambda:self.m.current['status']=='error')
            self.assertIsNone(self.m.current['seconds'])
            self.assertFalse(self.m.history)
            self.assertFalse(self.task.done())

    async def test_initial_text_is_unmeasured_and_missing_speech_end_not_borrowed(self):
        await self.start(initial_text='startup greeting')
        await until(lambda:self.client.create_response.await_count==1)
        meta=self.client.create_response.call_args.kwargs['metadata']
        await self.reply('greet',meta)
        await until(lambda:len(self.audio.tags)==1)
        self.assertIsNone(self.audio.tags[0])
        self.assertIsNone(self.m.current)

    async def test_stop_defers_new_turn_until_cancelled_response_done(self):
        await self.start()
        meta = await self.user('u1')
        for event in ({'type':'response.created','response':{'id':'old','metadata':meta}},
                      {'type':'response.output_audio.delta','response_id':'old','item_id':'old-item',
                       'delta':base64.b64encode(b'\x01\x00').decode()}):
            await self.client.events.put(event)
        await until(lambda:len(self.audio.tags)==1)
        old_tag=self.audio.tags[0]
        self.desk.gesture.press()
        await until(lambda:self.m.current['status']=='cancelled')
        pending=asyncio.create_task(self.user('u2'))
        await until(lambda:self.m.current['turn']==2 and self.m.current['status']=='waiting')
        self.assertEqual(self.client.create_response.await_count,1)
        await self.client.events.put({'type':'response.done','response':{'id':'old'}})
        meta2=await pending
        await self.reply('new',meta2)
        await until(lambda:len(self.audio.tags)==2)
        self.audio.callback(old_tag,time.monotonic()+3)
        self.assertFalse(self.m.history)
        self.audio.callback(self.audio.tags[-1],self.m.current['ended_at']+2)
        self.assertEqual(self.m.history[0]['turn'],2)

    async def test_silence_finishes_unmeasured_only_after_buffer_drain(self):
        await self.start()
        await self.reply('r1',await self.user('u1'))
        await until(lambda:len(self.audio.tags)==1)
        self.assertEqual(self.m.current['status'],'waiting')
        # Model a device consuming an all-zero block: no callback marker emitted.
        self.audio.buffered=0
        await until(lambda:self.m.current['status']=='no_audio')
        self.assertIsNone(self.m.current['seconds'])


class RequestContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_optional_metadata_and_event_id_preserve_default_payload(self):
        client=RealtimeClient(RealtimeClientOptions(api_key='test',model='test',voice='test',
            language='en',transcription_prompt='',instructions='',barge_in_enabled=False))
        from unittest.mock import AsyncMock
        client.send_event=AsyncMock()
        await client.create_response()
        self.assertEqual(client.send_event.call_args.args[0],
            {'type':'response.create','response':{'output_modalities':['audio']}})
        await client.create_response(metadata={'mindmate_latency':'abc'},event_id='abc')
        self.assertEqual(client.send_event.call_args.args[0],{'type':'response.create',
            'event_id':'abc','response':{'output_modalities':['audio'],'metadata':{'mindmate_latency':'abc'}}})


if __name__ == '__main__':
    unittest.main()
