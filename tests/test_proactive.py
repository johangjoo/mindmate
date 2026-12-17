from __future__ import annotations
import asyncio
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from proactive.policy import allowed, candidate, task_window
from proactive.runtime import ProactiveRuntime, Offer
from proactive.playback import play_reminder
from proactive.vlm_server import create_app
from server.proactive_api import Settings, create_router
from gesture_input import GestureInput
from ui_bridge import KioskBridge, wait_for_wake
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

NOW = datetime(2026,11,11,3,tzinfo=timezone.utc)


def task(**changes):
    return dict(task_id=1,title='발표',due_date='2026-11-13',due_time='12:00',
                scheduled_at='2026-11-13T12:00:00+09:00',timezone='Asia/Seoul',status='pending',revision=0,**changes)


def settings():
    return dict(enabled=True,timezone='Asia/Seoul',windows=[dict(day=3,start='09:00',end='22:00')],
                pause_until=None,settings_version=1)


class PolicyTests(unittest.TestCase):
    def test_exact_48h_and_expiration(self):
        t = task()
        self.assertIsNone(candidate(t,NOW-timedelta(microseconds=1)))
        self.assertIsNotNone(candidate(t,NOW))
        self.assertIsNone(candidate(t,NOW+timedelta(hours=48)))

    def test_date_only_two_calendar_days(self):
        t = task();t.update(due_time=None,scheduled_at=None)
        start,end = task_window(t)
        self.assertEqual(start.isoformat(),'2026-11-11T00:00:00+09:00')
        self.assertEqual(end.isoformat(),'2026-11-14T00:00:00+09:00')
        self.assertIsNone(t['due_time'])

    def test_no_unknown_cancelled_or_unresolved(self):
        for changes in (dict(due_date=None),dict(status='completed'),dict(status='cancelled'),dict(scheduled_at=None)):
            t=task();t.update(changes)
            self.assertIsNone(candidate(t,NOW))

    def test_revision_invalidates(self):
        a=task();b=dict(a,title='새 일정')
        self.assertNotEqual(candidate(a,NOW)['version'],candidate(b,NOW)['version'])

    def test_overnight_windows_and_pause(self):
        s=settings();s['windows']=[dict(day=3,start='22:00',end='02:00')]
        self.assertTrue(allowed(s,datetime.fromisoformat('2026-11-12T01:00:00+09:00')))
        self.assertFalse(allowed(s,datetime.fromisoformat('2026-11-12T02:00:00+09:00')))
        s['pause_until']='2026-11-13T00:00:00+09:00'
        self.assertFalse(allowed(s,datetime.fromisoformat('2026-11-12T01:00:00+09:00')))

    def test_settings_reject_overlap_and_invalid_zone(self):
        for changes in (dict(timezone='Not/AZone'),dict(windows=[dict(day=1,start='12:00',end='12:00')]),
                        dict(windows=[dict(day=1,start='23:00',end='02:00'),dict(day=2,start='01:00',end='03:00')])):
            s=settings();s.update(changes)
            with self.assertRaises(ValueError):Settings(**s)


class VLMTests(unittest.TestCase):
    def test_auth_request_and_capture_contract(self):
        from PIL import Image
        backend=SimpleNamespace(infer=Mock(return_value=dict(attention='CASUAL',decision='ASK_PERMISSION',person_count=1)))
        client=TestClient(create_app('a'*24,backend))
        buf=io.BytesIO();Image.new('RGB',(64,64)).save(buf,format='JPEG')
        now=time.time()
        body=dict(request_id='test',frames=[dict(timestamp=now+o,jpeg=base64.b64encode(buf.getvalue()).decode()) for o in (-10,-5,0)])
        self.assertEqual(client.post('/v1/intent',json=body).status_code,401)
        headers={'Authorization':'Bearer '+'a'*24}
        r=client.post('/v1/intent',json=body,headers=headers)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['observed_at'],now)
        body['frames'][1]['timestamp']=now-9
        self.assertEqual(client.post('/v1/intent',json=body,headers=headers).status_code,422)
        self.assertEqual(backend.infer.call_count,1)

    def test_unauthenticated_companion_cannot_write(self):
        db=Mock()
        def authenticate(user_id:str):raise HTTPException(401,'no key')
        app=FastAPI();app.include_router(create_router(db,authenticate))
        client=TestClient(app)
        self.assertEqual(client.get('/users/u/proactive-snapshot').status_code,401)
        self.assertEqual(client.put('/users/u/proactive-settings',json=settings()).status_code,401)
        db.assert_not_called()

    def test_settings_version_conflict(self):
        conn=Mock()
        conn.execute.return_value.fetchone.side_effect=[dict(body=settings(),version=2),None]
        @contextmanager
        def db():yield conn
        app=FastAPI();app.include_router(create_router(db,lambda user_id:None))
        r=TestClient(app).put('/users/u/proactive-settings',json=settings())
        self.assertEqual(r.status_code,409)
        self.assertFalse(any('INSERT' in c.args[0] for c in conn.execute.call_args_list))

    def test_claim_deduplicates_and_rejects_changed_task(self):
        row=task(); now=datetime.now(timezone.utc)
        row.update(due_date=now.date()+timedelta(days=1),scheduled_at=now+timedelta(days=1))
        item=candidate(row,now)
        value=dict(device_id='pi',task_id=1,version=item['version'],settings_version=1)
        s=settings();s['windows']=[dict(day=d,start='00:00',end='23:59') for d in range(7)]
        # Pin policy time to avoid a test depending on wall-clock minute boundaries.
        conn=Mock()
        def execute(sql,args):
            result=None
            if 'SELECT * FROM proactive_devices' in sql:
                result=dict(device_id='pi',name='robot',last_seen_at=now,applied_settings_version=1,revision=0)
            elif 'SELECT body, version' in sql:result=dict(body=s,version=1)
            elif 'SELECT applied_settings_version' in sql:result=dict(applied_settings_version=1)
            elif 'SELECT * FROM future_tasks' in sql:result=row
            return SimpleNamespace(fetchone=lambda:result)
        conn.execute.side_effect=execute
        @contextmanager
        def db():yield conn
        app=FastAPI();app.include_router(create_router(db,lambda user_id:None))
        with patch('server.proactive_api.allowed',return_value=True):
            client=TestClient(app)
            self.assertEqual(client.post('/users/u/reminder-claims',json=value).json()['detail'],'already attempted')
            conn.reset_mock()
            value['version']='outdated'
            self.assertEqual(client.post('/users/u/reminder-claims',json=value).status_code,409)
            self.assertFalse(any('INSERT' in c.args[0] for c in conn.execute.call_args_list))

    def test_delivery_cannot_cross_device_or_reopen_completed(self):
        conn=Mock();conn.execute.return_value.fetchone.return_value=dict(device_id='pi',status='completed')
        @contextmanager
        def db():yield conn
        app=FastAPI();app.include_router(create_router(db,lambda user_id:None))
        client=TestClient(app)
        self.assertEqual(client.post('/users/u/reminder-deliveries/d',json=dict(device_id='other',status='playing')).status_code,404)
        self.assertEqual(client.post('/users/u/reminder-deliveries/d',json=dict(device_id='pi',status='playing')).status_code,409)
        self.assertFalse(any(c.args[0].lstrip().startswith('UPDATE') for c in conn.execute.call_args_list))


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def make_runtime(self):
        ui=KioskBridge();ui.update(mode='idle',pir='motion')
        frame=dict(captured_at=100,signature=[50]*64)
        camera=SimpleNamespace(latest_frame=lambda:frame,last_scene_change=0)
        r=ProactiveRuntime(Mock(),Mock(),camera,ui,speak=True,clock=lambda:100)
        r.snapshot=dict(settings=settings(),candidates=[candidate(task(),NOW)])
        r.fetched=100;r.server_at=NOW
        offer=Offer(r.snapshot['candidates'][0],1,100,[50]*64,'study')
        return r,offer,frame

    async def test_stale_scene_and_changed_settings_block(self):
        r,o,f=self.make_runtime()
        self.assertIsNone(r.gate(o))
        r.camera.last_scene_change=101
        self.assertIsNotNone(r.gate(o))
        r.camera.last_scene_change=0
        r.snapshot['settings']['settings_version']=2
        self.assertIsNotNone(r.gate(o))
        r.snapshot['settings']['settings_version']=1;o.observed=70
        self.assertIsNotNone(r.gate(o))

    async def test_snapshot_failure_clears_opportunity(self):
        r,o,f=self.make_runtime();r.offer=o
        r.api.snapshot=AsyncMock(side_effect=OSError())
        self.assertFalse(await r.validate(o))
        self.assertIsNone(r.snapshot)
        self.assertIsNone(r.offer)

    async def test_started_audio_survives_observation_age_but_not_expired_task(self):
        r,o,f=self.make_runtime()
        o.observed=70
        r.camera.last_scene_change=99
        self.assertIsNotNone(r.gate(o))
        self.assertIsNone(r.gate(o,playing=True))
        o.task['expires_at']=NOW.isoformat()
        self.assertEqual(r.gate(o,playing=True),'일정 만료')

    async def test_started_audio_still_stops_for_settings_or_sensor_failure(self):
        r,o,f=self.make_runtime()
        r.snapshot['settings']['enabled']=False
        self.assertIsNotNone(r.gate(o,playing=True))
        r.snapshot['settings']['enabled']=True
        r.ui.update(pir='error')
        self.assertEqual(r.gate(o,playing=True),'움직임 대기')

    async def test_waiter_releases_wake_mic_on_notification(self):
        closed=asyncio.Event()
        async def wake():
            try:await asyncio.Future()
            finally:closed.set()
        r,o,f=self.make_runtime();r.offer=o
        r.camera.display_state=lambda:'ready'
        detector=SimpleNamespace(wait_for_wake_phrase=wake)
        # Start a scheduled wake task before offering to exercise its cancellation finally.
        original=r.take_offer
        calls=0
        def take():
            nonlocal calls
            calls+=1
            return original() if calls>1 else None
        r.take_offer=take
        self.assertEqual(await wait_for_wake(detector,r.ui,proactive=r),'__proactive__')
        self.assertTrue(closed.is_set())

    async def test_preplay_changed_conditions_prevent_claim(self):
        r,o,f=self.make_runtime();r.validate=AsyncMock(side_effect=[True,False]);r.api.claim=AsyncMock()
        async def pcm(*a,**kw):yield b'\0'*100
        audio=Mock()
        await play_reminder(r,o,SimpleNamespace(stream_pcm=pcm),audio,'study',Mock(),AsyncMock())
        r.api.claim.assert_not_called();audio.queue_output_audio.assert_not_called()

    async def test_cancel_after_play_clears_and_reports_interrupted(self):
        r,o,f=self.make_runtime();r.validate=AsyncMock(return_value=True)
        r.api.claim=AsyncMock(return_value=dict(delivery_id='d'))
        r.api.outcome=AsyncMock()
        async def pcm(*a,**kw):yield b'\0'*100
        audio=Mock();audio.get_buffered_output_duration.return_value=1
        audio.queue_output_audio.return_value=100/48000
        t=asyncio.create_task(play_reminder(r,o,SimpleNamespace(stream_pcm=pcm),audio,'study',Mock(),AsyncMock()))
        async with asyncio.timeout(1):
            while not audio.queue_output_audio.called:await asyncio.sleep(.01)
        t.cancel()
        with self.assertRaises(asyncio.CancelledError):await t
        audio.clear_output_audio.assert_called()
        self.assertEqual(r.api.outcome.call_args.args[1],'interrupted')

    async def test_frame_triplet_uses_capture_times(self):
        g=GestureInput();now=time.monotonic()
        for offset in (-10,-5,0):g.frames.append(dict(captured_at=now+offset,timestamp=100+offset))
        self.assertEqual(len(g.frame_triplet()),3)
        g.frames[1]['captured_at']=now-7
        self.assertIsNone(g.frame_triplet())


class ProactiveSessionTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, during_preparation):
        from test_gesture_session import FakeClient, FakeAudio, until
        from console_session import run_console_session
        client,audio=FakeClient(),FakeAudio()
        gesture=GestureInput();gesture.start=Mock();gesture.close=Mock()
        ui=KioskBridge()
        runtime=SimpleNamespace(validate=AsyncMock(return_value=True),text=lambda o:'내일 발표예요.',
            gate=lambda o,**kwargs:None,ui=ui,api=SimpleNamespace(
                claim=AsyncMock(return_value={'delivery_id':'d'}),outcome=AsyncMock()))
        preparing=asyncio.Event()
        async def pcm(*args,**kwargs):
            preparing.set()
            if during_preparation:await asyncio.Future()
            yield b'\0'*100
        offer=SimpleNamespace(task={},settings_version=1)
        with patch('console_session.poll_console_command',return_value=None), \
             patch('proactive.opener.ReminderOpener.generate',AsyncMock(return_value='내일 발표 준비는 잘 돼?')):
            session=asyncio.create_task(run_console_session(client,audio,60,during_preparation,
                tts_client=SimpleNamespace(stream_pcm=pcm),gesture_input=gesture,ui=ui,
                shared_gesture=True,proactive=runtime,notification=offer))
            try:
                await asyncio.wait_for(preparing.wait(),2)
                if during_preparation:
                    await audio.input.put(SimpleNamespace(pcm16=b'user',captured_at=time.time()))
                    await until(lambda:client.send_input_audio.await_count>0)
                    await client.events.put({'type':'input_audio_buffer.speech_started'})
                    await asyncio.sleep(.15)
                    runtime.api.claim.assert_not_awaited()
                    self.assertEqual(audio.queued,[])
                else:
                    await until(lambda:audio.buffered>0)
                    gesture.events.put(time.monotonic())
                    await until(lambda:audio.buffered==0)
                    await until(lambda:runtime.api.outcome.await_count>=2)
                    self.assertEqual(runtime.api.outcome.call_args.args[1],'interrupted')
                self.assertEqual(ui.state['mode'],'listening')
                self.assertFalse(session.done())
                client.create_response.assert_not_awaited()
            finally:
                session.cancel()
                await asyncio.gather(session,return_exceptions=True)
        gesture.close.assert_not_called()
        client.close.assert_awaited_once()

    async def test_stop_during_reminder_keeps_listening_and_shared_camera(self):
        await self.exercise(False)

    async def test_speech_during_preparation_cancels_reminder_without_claim(self):
        await self.exercise(True)


if __name__=='__main__':unittest.main()
