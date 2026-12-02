import asyncio
from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

import test_proactive as baseline
from proactive.client import CompanionClient
from proactive.playback import play_reminder
from proactive.runtime import Offer
from ui_bridge import wait_for_wake


class FollowupRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setup_runtime(self):
        runtime,normal,frame=baseline.RuntimeTests().make_runtime()
        task=dict(normal.task,task_id=2,version='followup-v1',kind='followup',
                  expires_at=(baseline.NOW+timedelta(days=3)).isoformat())
        followup=Offer(task,1,100,[50]*64,'study')
        return runtime,normal,followup

    async def test_normal_candidate_priority_even_if_followup_first(self):
        r,n,f=self.setup_runtime()
        r.snapshot['candidates']=[f.task,n.task]
        self.assertEqual(r._candidate_tasks()[0]['task_id'],n.task['task_id'])
        self.assertEqual(r.gate(f),'다가오는 일정 우선')
        self.assertIsNone(r.gate(f,playing=True))

    async def test_kind_and_task_identity_cannot_be_substituted(self):
        r,n,f=self.setup_runtime()
        for replacement in (dict(f.task,task_id=99),dict(f.task,kind='reminder')):
            r.snapshot['candidates']=[replacement]
            self.assertEqual(r.gate(f),'일정 변경 또는 만료')

    async def test_followup_cooldown_does_not_block_upcoming(self):
        r,n,f=self.setup_runtime()
        r.snapshot['candidates']=[f.task];r.offer=f
        self.assertIs(r.take_offer(),f)
        self.assertFalse(r.cooling_down(n.task))
        self.assertTrue(r.cooling_down(f.task))
        r.snapshot['candidates']=[n.task];r.offer=n
        self.assertIs(r.take_offer(),n)
        self.assertTrue(r.cooling_down(f.task))

    async def test_conversation_wins_before_offer_consumption(self):
        r,n,f=self.setup_runtime();r.offer=n;r.ui.update(mode='listening')
        self.assertIsNone(r.take_offer())
        self.assertEqual(r.cooldown_until,0)

    async def test_wake_completed_during_scene_tick_wins(self):
        done=asyncio.Event()
        async def wake():await done.wait();return 'hello'
        async def tick(_):done.set();await asyncio.sleep(0)
        r,n,f=self.setup_runtime();r.offer=n;r.camera.display_state=lambda:'ready'
        scene=SimpleNamespace(tick=tick,cancel=AsyncMock())
        result=await wait_for_wake(SimpleNamespace(wait_for_wake_phrase=wake),r.ui,proactive=r,scene=scene)
        self.assertEqual(result,'hello')
        self.assertIsNone(r.pending)

    async def test_cancelled_claim_is_closed_without_audio(self):
        r,n,f=self.setup_runtime();r.validate=AsyncMock(return_value=True)
        started=asyncio.Event();release=asyncio.Event()
        async def claim(*_):started.set();await release.wait();return {'delivery_id':'d'}
        r.api.claim=claim;r.api.outcome=AsyncMock()
        async def pcm(*_,**kw):yield b'\0'*100
        audio=Mock();flag=False
        job=asyncio.create_task(play_reminder(r,n,SimpleNamespace(stream_pcm=pcm),audio,'study',Mock(),AsyncMock(),should_cancel=lambda:flag))
        await started.wait();flag=True;job.cancel();release.set()
        with self.assertRaises(asyncio.CancelledError):await job
        audio.queue_output_audio.assert_not_called()
        audio.clear_output_audio.assert_not_called()
        r.api.outcome.assert_awaited_once_with('d','deferred','user_preempted')

    async def test_preempted_after_playing_ack_blocks_first_sample(self):
        r,n,f=self.setup_runtime();r.validate=AsyncMock(return_value=True)
        r.api.claim=AsyncMock(return_value={'delivery_id':'d'})
        flag=False
        async def outcome(_,status,*args):
            nonlocal flag
            if status=='playing':flag=True
        r.api.outcome=AsyncMock(side_effect=outcome)
        async def pcm(*_,**kw):yield b'\0'*100
        audio=Mock()
        await play_reminder(r,n,SimpleNamespace(stream_pcm=pcm),audio,'study',Mock(),AsyncMock(),should_cancel=lambda:flag)
        audio.queue_output_audio.assert_not_called()

    async def test_client_explicit_kind_and_old_snapshot_switch(self):
        client=CompanionClient('https://example.invalid','u','test','device');client.call=AsyncMock()
        await client.snapshot();client.call.assert_awaited_with('/proactive-snapshot?include_followups=true')
        await client.snapshot(include_followups=False);client.call.assert_awaited_with('/proactive-snapshot')
        await client.claim({'task_id':1,'version':'v','kind':'followup'},2)
        self.assertEqual(client.call.call_args.args[2]['kind'],'followup')

    async def test_empty_audio_queue_without_playback_does_not_confirm_speech(self):
        r,n,_=self.setup_runtime()
        r.validate=AsyncMock(return_value=True)
        r.gate=Mock(return_value=None)
        r.api.claim=AsyncMock(return_value={'delivery_id':'d'})
        r.api.outcome=AsyncMock()
        async def pcm(*_,**kw):yield b'\0' * 48000
        audio=Mock()
        audio.queue_output_audio.return_value=1
        audio.get_buffered_output_duration.return_value=0
        audio.get_played_output_duration_ms.return_value=200
        complete=AsyncMock()
        await play_reminder(r,n,SimpleNamespace(stream_pcm=pcm),audio,'study',Mock(),complete)
        complete.assert_not_awaited()
        self.assertEqual(r.api.outcome.call_args.args,('d','unknown','playback_not_confirmed'))

    async def test_lost_playback_receipt_is_retried_on_the_same_delivery(self):
        client=CompanionClient('https://example.invalid','u','test','device')
        client.call=AsyncMock(side_effect=[TimeoutError(),{'status':'completed'}])
        result=await client.outcome('receipt','completed')
        self.assertEqual(result,{'status':'completed'})
        self.assertEqual(client.call.await_args_list[0],client.call.await_args_list[1])


if __name__=='__main__':unittest.main()
