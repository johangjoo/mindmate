import asyncio
import base64
import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pc_test_app.backend import Desk, SimulatedGesture
from pc_test_app.server import create_app


class FakeCamera(SimulatedGesture):
    def __init__(self, **kwargs):
        super().__init__()
        self.hand_enabled = False
        self.closed = False
        self.frame = dict(captured_at=time.monotonic(),jpeg=base64.b64encode(b'fake-jpeg').decode())
    def set_hand_enabled(self, enabled):
        self.hand_enabled = enabled
        self.clear()
    def latest_frame(self):
        return self.frame
    def close(self):
        self.closed = True
        self.clear()


async def fake_session(desk):
    desk.ui.update(mode='speaking')
    while desk.control.empty():
        if desk.gesture.take_stop():
            desk.ui.update(mode='listening')
        await asyncio.sleep(.005)


class CameraLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_camera_only_hands_during_session_stop_keeps_listening(self):
        desk = Desk(session_runner=fake_session)
        self.assertEqual(desk.camera_source,'simulated')
        with patch('pc_test_app.camera.DeskCamera',FakeCamera), patch('pathlib.Path.is_file',return_value=True):
            await desk.command(dict(type='camera',source='real',index=0))
        camera = desk.gesture
        self.assertFalse(camera.hand_enabled)
        self.assertEqual(desk.snapshot()['gesture_state'],'off')
        self.assertIsNotNone(desk.preview_frame())
        desk.start_session()
        await asyncio.sleep(.02)
        self.assertTrue(camera.hand_enabled)
        with self.assertRaises(ValueError):
            await desk.command(dict(type='camera',source='simulated'))
        await desk.command(dict(type='stop'))
        await asyncio.sleep(.02)
        self.assertEqual(desk.ui.state['mode'],'listening')
        self.assertTrue(desk.active)
        await desk.end()
        await desk.session_task
        self.assertFalse(camera.hand_enabled)
        self.assertFalse(camera.closed)
        await desk.close_camera()
        self.assertTrue(camera.closed)
        self.assertIsNone(desk.preview_frame())
        self.assertEqual(desk.camera_source,'simulated')
        await desk.close()

    async def test_bad_selection_and_stale_preview(self):
        desk = Desk()
        for source,index in (('unknown',0),('real',True),('real',-1),('real',10)):
            with self.assertRaises(ValueError):
                await desk.set_camera_source(source,index)
        with patch('pathlib.Path.is_file',return_value=False):
            with self.assertRaises(ValueError):
                await desk.set_camera_source('real')
        self.assertFalse(desk.camera_changing)
        self.assertEqual(desk.camera_source,'simulated')
        desk.gesture=FakeCamera();desk.camera_source='real'
        desk.gesture.frame['captured_at'] -= 3
        self.assertIsNone(desk.preview_frame())
        await desk.close()


class PreviewRouteTests(unittest.TestCase):
    def test_loopback_preview_empty_fresh_stale_and_foreign_origin(self):
        desk=Desk()
        with TestClient(create_app(desk,configure=False),base_url='http://127.0.0.1:18768') as c:
            self.assertEqual(c.get('/api/camera.jpg').status_code,204)
            desk.gesture=FakeCamera();desk.camera_source='real'
            response=c.get('/api/camera.jpg')
            self.assertEqual(response.content,b'fake-jpeg')
            self.assertEqual(response.headers['cache-control'],'no-store')
            self.assertEqual(c.get('/api/camera.jpg',headers={'Origin':'https://foreign.invalid'}).status_code,403)
            desk.gesture.frame['captured_at']-=3
            self.assertEqual(c.get('/api/camera.jpg').status_code,204)


if __name__=='__main__':
    unittest.main()
