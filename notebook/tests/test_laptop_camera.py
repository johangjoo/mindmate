import asyncio
import base64
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pc_test_app.backend import Desk
from pc_test_app.test_recording import TestRecorder
from pc_test_app.camera import DeskCamera
from pc_test_app.server import create_app
from fastapi.testclient import TestClient


class LaptopCameraTests(unittest.IsolatedAsyncioTestCase):
    async def test_diagnostic_never_registers_or_starts_reminders(self):
        desk = Desk()
        desk.diagnostic = desk.config_ready = True
        with patch('pc_test_app.reminders.configured') as factory:
            desk.start_reminders()
            factory.assert_not_called()
        with self.assertRaises(ValueError):
            await desk.command({'type': 'reminders', 'enabled': True})
        self.assertFalse(desk.snapshot()['reminder_enabled'])
        await desk.close()

    async def test_camera_is_explicit_and_released_on_switch_and_close(self):
        desk = Desk()
        desk.diagnostic = True
        camera = Mock(error=None)
        camera.latest_frame.return_value = None
        with patch('pc_test_app.camera.DeskCamera', return_value=camera):
            camera.start.assert_not_called()
            await desk.command({'type': 'camera', 'source': 'real', 'index': 0})
            camera.start.assert_called_once()
            self.assertIs(desk.gesture, camera)
            self.assertTrue(camera.share_frames)
            self.assertFalse(desk.analysis.enabled)
            self.assertIsNone(desk.analysis.photo_round)
            await desk.stop_camera()
            camera.close.assert_called_once()
            self.assertIsNone(desk.preview_frame())
            self.assertEqual(desk.camera_source, 'simulated')
        await desk.close()

    async def test_analysis_needs_fresh_triplet_and_does_not_trigger_conversation(self):
        desk = Desk()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addAsyncCleanup(desk.close)
        desk.analysis.recorder = TestRecorder(directory=Path(directory.name))
        desk.diagnostic = True
        desk.camera_source = 'real'
        desk.gesture = DeskCamera()
        desk.viewers = 1
        now = [100.0]
        desk.analysis.clock = lambda: now[0]
        desk.preview_frame = lambda: desk.gesture.latest_frame()
        desk._config = SimpleNamespace(memory_server_url='https://example.test',
            memory_user_id='user', memory_api_key='private-test-key')
        with self.assertRaises(ValueError):
            await desk.command({'type': 'analyze', 'scenario': '휴식'})
        desk.gesture.frames.extend(dict(timestamp=t, captured_at=t, jpeg='unused') for t in (90,95,100))
        desk.analysis.set_enabled(False)
        frames = [dict(timestamp=t, captured_at=t, jpeg='new') for t in (100.1,105.1,110.1)]
        expected = dict(variant='j', valid=True, allowed=True, now='rest', error=None,
                        generation_s=1.0, server_s=1.2, run_index=1)
        with patch('pc_test_app.scene_analysis.BenchmarkClient') as factory:
            factory.return_value.infer = AsyncMock(return_value=expected)
            await desk.command({'type': 'analyze', 'scenario': '휴식'})
            self.assertEqual(desk.snapshot()['analysis_collection']['count'], 0)
            for frame in frames:
                now[0] = frame['captured_at']
                desk.gesture.frames.append(frame)
                desk.analysis.tick()
                await asyncio.sleep(0)
            await desk.analysis.work
            factory.return_value.infer.assert_awaited_once_with(frames, 'j')
            self.assertEqual(desk.analysis.result, expected)
            self.assertFalse(desk.active)
            self.assertIsNone(desk.reminders)
        await desk.close()

    async def test_camera_off_discards_pending_analysis(self):
        desk = Desk()
        desk.diagnostic = True
        desk.camera_source = 'real'
        desk.gesture = Mock(error=None)
        finish = asyncio.Event()
        desk.analysis.work = asyncio.create_task(finish.wait())
        await desk.stop_camera()
        self.assertFalse(desk.analysis.work.cancelled())
        self.assertTrue(desk.analysis.busy)
        self.assertIsNone(desk.analysis.result)
        finish.set()
        await desk.close()

    async def test_real_and_button_stop_use_the_same_fresh_event_queue(self):
        camera = DeskCamera()
        camera.set_hand_enabled(True)
        camera.events.put_nowait(time.monotonic()-2)
        self.assertFalse(camera.take_stop())
        camera.press()
        self.assertTrue(camera.take_stop())
        self.assertFalse(camera.take_stop())
        camera.press()
        camera.clear()
        self.assertFalse(camera.take_stop())


class PreviewTests(unittest.TestCase):
    def test_preview_never_opens_camera_and_rejects_stale_frames_and_external_hosts(self):
        desk = Desk()
        with TestClient(create_app(desk, configure=False),base_url='http://127.0.0.1:18768') as client:
            self.assertEqual(client.get('/api/camera.jpg').status_code, 204)
            camera = Mock(error=None)
            desk.gesture, desk.camera_source = camera, 'real'
            camera.latest_frame.return_value = dict(captured_at=time.monotonic(),jpeg=base64.b64encode(b'jpeg').decode())
            response = client.get('/api/camera.jpg')
            self.assertEqual(response.content, b'jpeg')
            self.assertEqual(response.headers['cache-control'], 'no-store')
            camera.latest_frame.return_value['captured_at'] -= 3
            self.assertEqual(client.get('/api/camera.jpg').status_code, 204)
            self.assertEqual(client.get('/api/camera.jpg',headers={'host':'evil.test'}).status_code, 403)
            camera.start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
