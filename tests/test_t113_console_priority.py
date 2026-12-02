"""User-first reminder races with fake audio and Realtime; no model/device calls."""
import asyncio
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from test_gesture_session import FakeAudio, FakeClient, until
from console_session import run_console_session
from ui_bridge import KioskBridge


QUESTION = '내일 병원 예약 준비는 됐어?'
USER = '기억 시스템 구조부터 설명해 줘'


class ConsolePriorityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client, self.audio, self.ui = FakeClient(), FakeAudio(), KioskBridge()
        self.controls, self.lines = asyncio.Queue(), []
        self.preparing, self.release = asyncio.Event(), asyncio.Event()
        self.runtime = SimpleNamespace(validate=AsyncMock(return_value=True), text=lambda _:QUESTION,
            gate=lambda *args,**kwargs:None, ui=self.ui,
            api=SimpleNamespace(claim=AsyncMock(return_value={'delivery_id':'claim'}), outcome=AsyncMock()))
        self.poll = patch('console_session.poll_console_command',
                          side_effect=lambda:self.lines.pop(0) if self.lines else None)
        self.poll.start()
        self.session = None

    async def asyncTearDown(self):
        if self.session:
            self.session.cancel()
            await asyncio.gather(self.session, return_exceptions=True)
        self.poll.stop()

    async def start(self, *, initial_text=None, tts=None):
        async def pcm(*args, **kwargs):
            self.preparing.set()
            await self.release.wait()
            yield b'pcm'
        self.session = asyncio.create_task(run_console_session(
            self.client, self.audio, 60, False, initial_text=initial_text,
            tts_client=tts or SimpleNamespace(stream_pcm=pcm), ui=self.ui,
            proactive=self.runtime, notification=SimpleNamespace(task={},settings_version=1),
            session_control=self.controls))
        if initial_text:
            await until(lambda:self.client.create_response.await_count==1)
            return
        await until(lambda:any(c.args[0]['type']=='response.create' for c in self.client.send_event.call_args_list))
        request=next(c.args[0] for c in self.client.send_event.call_args_list if c.args[0]['type']=='response.create')
        self.draft = {'id':'opening','status':'completed','metadata':request['response']['metadata'],
                      'output':[{'type':'message','content':[{'type':'text','text':QUESTION}]}]}

    async def event(self, kind, **values):
        await self.client.events.put(dict(type=kind, **values))
        await asyncio.sleep(.02)

    async def finish_draft(self):
        await self.event('response.created', response=self.draft)
        await self.event('response.done', response=self.draft)
        await asyncio.wait_for(self.preparing.wait(),2)

    async def finish(self):
        await self.controls.put('sleep')
        return await asyncio.wait_for(self.session,2)

    async def test_speech_before_draft_preempts_without_discarding_first_audio(self):
        await self.start()
        captured=time.time()
        await self.event('input_audio_buffer.speech_started')
        await self.audio.input.put(SimpleNamespace(pcm16=b'first syllable',captured_at=captured))
        await until(lambda:self.client.send_input_audio.await_count==1)
        self.client.send_input_audio.assert_awaited_once_with(b'first syllable')
        await self.event('input_audio_buffer.speech_stopped')
        await self.event('conversation.item.input_audio_transcription.completed',transcript=USER)
        self.client.create_response.assert_awaited_once()
        await self.event('response.created',response=self.draft)
        await self.event('response.output_text.done',response_id='opening',text=QUESTION)
        await self.event('response.done',response=self.draft)
        self.assertEqual(self.ui.state['mode'],'thinking')
        self.assertEqual(self.audio.queued,[])
        self.runtime.api.claim.assert_not_awaited()
        self.assertEqual((await self.finish())[1],[{'role':'user','text':USER}])

    async def test_valid_transcript_during_synthesis_wins_without_speech_started(self):
        await self.start()
        await self.finish_draft()
        captured=time.time()
        await self.event('conversation.item.input_audio_transcription.completed',transcript=USER)
        self.release.set()
        await self.audio.input.put(SimpleNamespace(pcm16=b'next syllable',captured_at=captured))
        await until(lambda:self.client.send_input_audio.await_count==1)
        self.client.create_response.assert_awaited_once()
        self.runtime.api.claim.assert_not_awaited()
        self.assertEqual(self.audio.queued,[])
        self.assertFalse(any(c.args[0]['type']=='response.cancel' for c in self.client.send_event.call_args_list))
        self.assertEqual(self.ui.state['mode'],'thinking')
        self.assertEqual((await self.finish())[1],[{'role':'user','text':USER}])

    async def test_initial_text_never_starts_unsolicited_question(self):
        await self.start(initial_text=USER)
        await asyncio.sleep(.55)
        self.assertFalse(any(c.args[0]['type']=='response.create' for c in self.client.send_event.call_args_list))
        self.assertFalse(self.preparing.is_set())
        self.runtime.api.claim.assert_not_awaited()
        self.assertEqual((await self.finish())[1],[{'role':'user','text':USER}])

    async def test_console_text_preempts_preparing_question(self):
        await self.start()
        self.lines.append(USER)
        await until(lambda:self.client.create_response.await_count==1)
        await self.event('response.created',response=self.draft)
        await self.event('response.done',response=self.draft)
        self.assertEqual(self.audio.queued,[])
        self.runtime.api.claim.assert_not_awaited()
        self.assertEqual((await self.finish())[1],[{'role':'user','text':USER}])

    async def test_invalid_transcript_does_not_preempt_without_speech_signal(self):
        await self.start()
        await self.event('conversation.item.input_audio_transcription.completed',transcript='배경 소음')
        await self.finish_draft()
        self.release.set()
        await until(lambda:self.audio.buffered>0)
        self.client.create_response.assert_not_awaited()
        self.runtime.api.claim.assert_awaited_once()

    async def test_preemption_during_claim_preserves_receipt_without_audio(self):
        claim_entered, claim_release = asyncio.Event(), asyncio.Event()
        async def claim(*args):
            claim_entered.set()
            await claim_release.wait()
            return {'delivery_id':'committed'}
        self.runtime.api.claim.side_effect=claim
        await self.start()
        await self.finish_draft()
        self.release.set()
        await asyncio.wait_for(claim_entered.wait(),2)
        await self.event('conversation.item.input_audio_transcription.completed',transcript=USER)
        self.client.create_response.assert_awaited_once()
        claim_release.set()
        await until(lambda:self.runtime.api.outcome.await_count==1)
        self.runtime.api.outcome.assert_awaited_once_with('committed','deferred','user_preempted')
        self.assertEqual(self.audio.queued,[])
        self.assertEqual(self.ui.state['mode'],'thinking')


if __name__=='__main__':
    unittest.main()
