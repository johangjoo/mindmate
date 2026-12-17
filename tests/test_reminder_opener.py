import asyncio
import base64
import time
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_gesture_session import FakeClient, FakeAudio, until
from console_session import run_console_session
from gesture_input import GestureInput
from ui_bridge import KioskBridge
from proactive.opener import ReminderOpener
from proactive.policy import reminder_text


QUESTION = '맞다, 오늘 교수님께 결제 컨펌받기로 했는데, 다 했어?'


class OpenerAudio(FakeAudio):
    """Model 24 kHz mono PCM16; clearing output does not count as playback."""
    def __init__(self):
        super().__init__()
        self.played_ms = 0

    def queue_output_audio(self, data):
        seconds = len(data) / 48000
        self.queued.append(data)
        self.buffered += seconds
        return seconds

    def finish_playback(self):
        self.played_ms += int(self.buffered * 1000)
        self.buffered = 0

    def reset_output_tracking(self):
        self.played_ms = 0

    def get_played_output_duration_ms(self):
        return self.played_ms


def response(opener, status='completed', text=QUESTION):
    return {'id': 'opening', 'metadata': {'mindmate_reminder': opener.token},
            'status': status, 'output': [{'type': 'message', 'content': [{'type': 'text', 'text': text}]}]}


class OpenerTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_reminder_is_inaudible_until_verified_and_claimed(self):
        for still_valid in (True, False):
            client, audio, controls = FakeClient(), OpenerAudio(), asyncio.Queue()
            sent = asyncio.Event()
            async def claim(*args):
                self.assertFalse(audio.queued)
                sent.set()
                return {'delivery_id':'fixture'}
            runtime = SimpleNamespace(validate=AsyncMock(side_effect=[True, still_valid, True]),
                text=lambda _:QUESTION, gate=lambda *a,**kw:None,
                api=SimpleNamespace(claim=AsyncMock(side_effect=claim),outcome=AsyncMock()))
            ui=KioskBridge()
            with patch('console_session.poll_console_command',return_value=None):
                session=asyncio.create_task(run_console_session(client,audio,60,False,ui=ui,
                    proactive=runtime,notification=SimpleNamespace(task={},settings_version=2),session_control=controls))
                try:
                    await until(lambda:bool(client.send_event.call_args_list))
                    request=next(c.args[0] for c in client.send_event.call_args_list if c.args[0]['type']=='response.create')
                    self.assertEqual(request['response']['output_modalities'],['audio'])
                    resp={'id':'opening','metadata':request['response']['metadata'],'status':'completed',
                          'output':[{'type':'message','content':[{'type':'audio','transcript':QUESTION}]}]}
                    await client.events.put({'type':'response.created','response':resp})
                    pcm=b'\x01\x00'*120
                    await client.events.put({'type':'response.output_audio.delta','response_id':'opening',
                                             'delta':base64.b64encode(pcm).decode()})
                    await asyncio.sleep(.02)
                    self.assertFalse(audio.queued)
                    await client.events.put({'type':'response.done','response':resp})
                    if still_valid:
                        await until(lambda:bool(audio.queued))
                        self.assertTrue(sent.is_set())
                        self.assertEqual(audio.queued,[pcm])
                        audio.finish_playback()
                        await until(lambda:runtime.api.outcome.await_count==2)
                        await until(lambda:ui.state.get('proactive_text')==QUESTION)
                        self.assertEqual(ui.state['proactive_text'],QUESTION)
                    else:
                        await until(lambda:runtime.validate.await_count>=2)
                        runtime.api.claim.assert_not_awaited()
                        self.assertFalse(audio.queued)
                    await controls.put('sleep')
                    await asyncio.wait_for(session,2)
                finally:
                    session.cancel()
                    await asyncio.gather(session,return_exceptions=True)

    async def test_malformed_native_audio_is_discarded(self):
        opener=ReminderOpener(FakeClient())
        task=asyncio.create_task(opener.generate_audio({},QUESTION,timeout=1))
        await asyncio.sleep(0)
        await opener.handle({'type':'response.created','response':response(opener)})
        await opener.handle({'type':'response.output_audio.delta','response_id':'opening','delta':'%!?'})
        with self.assertRaises(RuntimeError):
            await task
    async def test_pc_observer_hides_draft_until_playback_completion(self):
        from pc_test_app.backend import Desk, ObservedClient
        desk=Desk();client=ObservedClient(None,desk)
        events=[{'type':'response.created','response':{'id':'draft','metadata':{'mindmate_reminder':'token'}}},
                {'type':'response.output_text.done','response_id':'draft','text':QUESTION},
                {'type':'response.output_text.done','response_id':'normal','text':'평소 대화'}]
        async def receive(_client, handler):
            for event in events:await handler(event)
        with patch('pc_test_app.backend.RealtimeClient.receive_forever',receive):
            await client.receive_forever(AsyncMock())
        self.assertEqual([t['text'] for t in desk.transcripts],['평소 대화'])
        desk.ui.update(proactive_text=QUESTION)
        self.assertEqual([t['text'] for t in desk.transcripts],['평소 대화',QUESTION])

    async def test_failed_or_unbounded_draft_uses_question_fallback(self):
        for status,text in [('failed',QUESTION),('completed','x'*201+'?'),('completed','일정을 마쳤어.')]:
            opener=ReminderOpener(FakeClient())
            task=asyncio.create_task(opener.generate({},'준비됐어?'))
            await until(lambda:opener.future is not None)
            await opener.handle({'type':'response.done','response':response(opener,status,text)})
            self.assertEqual(await task,'준비됐어?')

    async def test_timeout_cancels_late_draft_without_affecting_normal_response(self):
        client=FakeClient();opener=ReminderOpener(client)
        self.assertEqual(await opener.generate({},'준비됐어?',timeout=.01),'준비됐어?')
        self.assertTrue(await opener.handle({'type':'response.created','response':response(opener)}))
        client.send_event.assert_any_await({'type':'response.cancel','response_id':'opening'})
        self.assertTrue(await opener.handle({'type':'response.output_text.done','response_id':'opening','text':QUESTION}))
        self.assertFalse(await opener.handle({'type':'response.created','response':{'id':'normal'}}))

    def test_fallback_distinguishes_today_and_future(self):
        task={'due_date':'2026-11-16','due_time':None,'timezone':'Asia/Seoul','title':'결제 컨펌하기'}
        self.assertIn('다 했어?',reminder_text(task,datetime.fromisoformat('2026-11-16T20:00:00+09:00')))
        self.assertIn('준비는',reminder_text(task,datetime.fromisoformat('2026-11-15T20:00:00+09:00')))


class OpeningSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client,self.audio,self.ui=FakeClient(),OpenerAudio(),KioskBridge()
        self.gesture=GestureInput();self.gesture.start=Mock();self.gesture.close=Mock()
        self.runtime=SimpleNamespace(validate=AsyncMock(return_value=True),text=lambda o:'오늘 일정 다 했어?',
            gate=lambda o,**kwargs:None,ui=self.ui,api=SimpleNamespace(
                claim=AsyncMock(return_value={'delivery_id':'d'}),outcome=AsyncMock()))
        self.preparing=asyncio.Event();self.release=asyncio.Event();self.spoken=[]
        async def pcm(text,**kwargs):
            self.spoken.append(text);self.preparing.set();await self.release.wait();yield b'\0'*100
        self.controls=asyncio.Queue()
        self.poll=patch('console_session.poll_console_command',return_value=None);self.poll.start()
        self.session=asyncio.create_task(run_console_session(self.client,self.audio,60,False,
            tts_client=SimpleNamespace(stream_pcm=pcm),gesture_input=self.gesture,ui=self.ui,
            shared_gesture=True,proactive=self.runtime,notification=SimpleNamespace(task={},settings_version=1),
            session_control=self.controls))
        await until(lambda:any(c.args[0]['type']=='response.create' for c in self.client.send_event.call_args_list))
        self.request=next(c.args[0] for c in self.client.send_event.call_args_list if c.args[0]['type']=='response.create')
        self.response={'id':'opening','metadata':self.request['response']['metadata'],'status':'completed',
            'output':[{'type':'message','content':[{'type':'text','text':QUESTION}]}]}

    async def asyncTearDown(self):
        self.session.cancel();await asyncio.gather(self.session,return_exceptions=True);self.poll.stop()

    async def event(self,name,**fields):
        await self.client.events.put({'type':name,**fields});await asyncio.sleep(.02)

    async def draft(self):
        await self.event('response.created',response=self.response)
        await self.event('response.output_text.done',response_id='opening',text=QUESTION)
        self.assertEqual(self.audio.queued,[])
        await self.event('response.done',response=self.response)

    async def test_playback_echo_guard_then_listens_and_answers_user(self):
        self.assertEqual(self.request['response']['conversation'],'none')
        self.assertEqual(self.request['response']['input'],[])
        await self.draft()
        await asyncio.wait_for(self.preparing.wait(),2)
        # Preparation is now open to the user's first question. Echo protection
        # begins only once actual output is queued.
        await self.audio.input.put(SimpleNamespace(pcm16=b'preparation',captured_at=time.time()))
        await until(lambda:self.client.send_input_audio.await_count==1)
        self.release.set();await until(lambda:self.audio.buffered>0)
        await self.event('input_audio_buffer.speech_started')
        self.assertGreater(self.audio.buffered,0)
        self.audio.finish_playback()
        await until(lambda:self.runtime.api.outcome.await_count==2)
        self.assertEqual(self.runtime.api.outcome.call_args.args[1],'completed')
        self.assertEqual(self.spoken,[QUESTION])
        await until(lambda:self.ui.state['mode']=='listening')
        self.assertEqual(self.ui.state['mode'],'listening')
        self.client.send_event.assert_any_await({'type':'conversation.item.create','item':{
            'type':'message','role':'assistant','content':[{'type':'output_text','text':QUESTION}]}})
        await asyncio.sleep(.23)
        await self.audio.input.put(SimpleNamespace(pcm16=b'answer',captured_at=time.time()))
        await until(lambda:self.client.send_input_audio.await_count==2)
        await self.event('conversation.item.input_audio_transcription.completed',transcript='아직 안 했어')
        self.client.create_response.assert_awaited_once()
        await self.controls.put('sleep')
        result=await asyncio.wait_for(self.session,2)
        self.assertEqual(result[1],[{'role':'assistant','text':QUESTION},{'role':'user','text':'아직 안 했어'}])

    async def test_stop_before_generation_completes_discards_late_question(self):
        await self.event('response.created',response=self.response)
        self.gesture.events.put(time.monotonic())
        await until(lambda:any(c.args[0]['type']=='response.cancel' for c in self.client.send_event.call_args_list))
        await self.event('response.done',response=self.response)
        self.assertEqual(self.audio.queued,[])
        self.runtime.api.claim.assert_not_awaited()
        self.assertEqual(self.ui.state['mode'],'listening')
        self.assertFalse(self.session.done())

    async def test_conditions_change_during_generation_prevents_synthesis_and_claim(self):
        self.runtime.validate.return_value=False
        await self.draft()
        await until(lambda:self.ui.state['mode']=='listening')
        self.assertFalse(self.preparing.is_set())
        self.runtime.api.claim.assert_not_awaited()
