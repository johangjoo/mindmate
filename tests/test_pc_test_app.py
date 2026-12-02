from __future__ import annotations
import asyncio
import base64
from dataclasses import replace
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from pc_test_app.backend import Desk, SimulatedGesture
from pc_test_app.server import create_app
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(.01)


class DeskTests(unittest.IsolatedAsyncioTestCase):
    async def test_sensor_controls_are_simulations_not_notifications(self):
        d=Desk()
        self.assertFalse(d.snapshot()['sensor_pass'])
        await d.command(dict(type='pir',present=True))
        self.assertTrue(d.snapshot()['sensor_pass'])
        self.assertEqual(d.snapshot()['task_status'],'deferred')
        self.assertFalse(d.active)
        await d.command(dict(type='scene',scene='study'))
        self.assertFalse(d.snapshot()['sensor_pass'])
        await d.command(dict(type='pir',present=False))
        self.assertFalse(d.snapshot()['pir'])

    async def test_runtime_owns_mode_and_rejects_scene_while_active(self):
        async def run(d):
            d.ui.update(mode='listening')
            await d.control.get()
        d=Desk(session_runner=run)
        await d.command(dict(type='start'))
        await until(lambda:d.ui.state['mode']=='listening')
        self.assertEqual(d.snapshot()['camera_mode'],'hand')
        for cmd in [dict(type='scene',scene='study'),dict(type='start'),dict(type='options',save_raw=True)]:
            with self.assertRaises(ValueError):await d.command(cmd)
        await d.command(dict(type='end'))
        await until(lambda:not d.active)
        self.assertEqual(d.snapshot()['camera_mode'],'scene')
        await d.close()

    async def test_cancel_during_connect_and_disconnect_release_session(self):
        d=Desk(session_runner=lambda d:asyncio.Event().wait())
        await d.command(dict(type='start'))
        await d.command(dict(type='end'))
        await until(lambda:not d.active and not d.stopping)
        self.assertEqual(d.ui.state['mode'],'idle')
        await d.command(dict(type='start'))
        await asyncio.sleep(0)
        await d.close()
        self.assertFalse(d.active)

    async def test_stop_controls_existing_session_and_accepts_next_speech(self):
        from test_gesture_session import FakeAudio, FakeClient
        from console_session import run_console_session
        audio,client=FakeAudio(),FakeClient()
        async def run(d):
            return await run_console_session(client,audio,60,False,ui=d.ui,
                gesture_input=d.gesture,shared_gesture=True,session_control=d.control)
        d=Desk(session_runner=run)
        with patch('console_session.poll_console_command',return_value=None):
            await d.command(dict(type='start'))
            try:
                await until(lambda:audio.start.await_count>0)
                await client.events.put(dict(type='response.created',response={'id':'r'}))
                await client.events.put(dict(type='response.output_audio.delta',response_id='r',
                    item_id='i',content_index=0,delta=base64.b64encode(b'pcm').decode()))
                await until(lambda:audio.buffered>0 and d.ui.state['mode']=='speaking')
                await d.command(dict(type='stop'))
                await until(lambda:audio.buffered==0 and d.ui.state['mode']=='listening')
                self.assertTrue(d.active)
                self.assertEqual(d.snapshot()['camera_mode'],'hand')
                client.send_event.assert_any_await({'type':'response.cancel','response_id':'r'})
                await client.events.put(dict(type='response.done',response={'id':'r','output':[]}))
                await client.events.put(dict(type='conversation.item.input_audio_transcription.completed',transcript='다른 이야기 해줘'))
                await until(lambda:client.create_response.await_count==1)
                await d.command(dict(type='end'))
                await until(lambda:not d.active)
                self.assertEqual(d.snapshot()['camera_mode'],'scene')
                audio.stop.assert_awaited_once()
                client.close.assert_awaited_once()
            finally:
                await d.close()

    async def test_save_opt_in_is_frozen_before_conversation_and_enqueues_p5(self):
        from config import load_config
        with patch.dict('os.environ',{'OPENAI_API_KEY':'test','MINDMATE_USER_ID':'example-user',
                                     'MINDMATE_PROFILE':'pc','MINDMATE_OUTPUT_MODE':'realtime_audio'}):
            c=replace(load_config(),memory_api_key='test',memory_server_url='http://test.invalid')
        for save in (False,True):
            d=Desk();d._config=c;d.output='realtime_audio';d.save_raw=save;d.session_started=time.monotonic()
            memory=Mock(verify=AsyncMock(return_value=True),get_memory_pack=AsyncMock(return_value=None),save_session=AsyncMock())
            d.memory=lambda:memory
            async def changed_setting(*args,**kwargs):
                # A later config mutation cannot change this conversation's consent.
                d.save_raw=not save
                return ('sleep',[{'role':'user','text':'시험'}],None,None)
            with patch('pc_test_app.backend.ObservedClient'),patch('pc_test_app.backend.ObservedAudio'), \
                 patch('tools.set_memory_server_config'),patch('tools.set_default_location'), \
                 patch('console_session.run_console_session',new=AsyncMock(side_effect=changed_setting)):
                await d._real_session()
            if save:memory.save_session.assert_awaited_once_with([{'role':'user','text':'시험'}],extract=True)
            else:memory.save_session.assert_not_awaited()

    async def test_invalid_input_does_not_change_state(self):
        d=Desk()
        for command in (dict(type='pir',present='yes'),dict(type='scene',scene='unknown'),
                        dict(type='options',input_device=123),dict(type='options',save_raw='yes'),
                        dict(type='stop'),dict(type='start')):
            with self.assertRaises(ValueError):await d.command(command)
        self.assertFalse(d.present)
        self.assertFalse(d.save_raw)


class TransportTests(unittest.TestCase):
    def test_loopback_host_and_websocket_origin_are_required(self):
        d=Desk()
        with TestClient(create_app(d,configure=False),base_url='http://127.0.0.1:18768') as c:
            self.assertEqual(c.get('/health').status_code,200)
            self.assertEqual(c.get('/api/state',headers={'Host':'evil.invalid:18768'}).status_code,403)
            self.assertEqual(c.get('/api/state',headers={'Origin':'http://evil.invalid'}).status_code,403)
            with self.assertRaises(WebSocketDisconnect):
                with c.websocket_connect('/ws',headers={'Host':'127.0.0.1:18768','Origin':'http://evil.invalid'}):pass
            with c.websocket_connect('/ws',headers={'Host':'127.0.0.1:18768','Origin':'http://127.0.0.1:18768'}) as ws:
                self.assertFalse(ws.receive_json()['active'])
                ws.send_json(dict(type='pir',present=True))
                for _ in range(10):
                    data=ws.receive_json()
                    if data.get('pir'):break
                self.assertTrue(data['pir'])
                self.assertFalse(data['active'])
                # Let the server consume disconnect before TestClient cancels
                # its AnyIO scope; otherwise teardown can race asyncio cleanup.
                ws.close()
                deadline=time.monotonic()+2
                while d.viewers and time.monotonic()<deadline:
                    time.sleep(.005)
                self.assertEqual(d.viewers,0)

    def test_public_snapshot_and_history_are_bounded_and_do_not_include_config(self):
        d=Desk();d._config={'api_key':'secret'}
        for i in range(150):d.record('시험',str(i))
        s=d.snapshot()
        self.assertEqual(len(s['logs']),100)
        self.assertNotIn('secret',str(s))
        self.assertFalse(s['save_raw'])


if __name__=='__main__':unittest.main()
