"""Offline notebook hand-test controls and paired preview transport."""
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
from fastapi.testclient import TestClient
from pc_test_app.backend import Desk
from pc_test_app.camera import DeskCamera
from pc_test_app.server import create_app
from pc_test_app.test_recording import TestRecorder


def frame(camera, *, at=None, payload=b'paired-image', point_x=.25):
    at = time.monotonic() if at is None else at
    return dict(captured_at=at, timestamp=1700000000 + at,
                jpeg=base64.b64encode(b'\xff\xd8' + payload + b'\xff\xd9').decode(),
                signature=[0]*64,
                hand_diagnostics=dict(mode_id=camera._hand_epoch, width=640, height=480,
                    landmarks=[dict(x=point_x, y=.5, z=0) for _ in range(21)],
                    candidate=True, latched=False, hold_s=.4, hold_target_s=1,
                    stop_count=0, last_stop_at=None, reason='candidate', processing_ms=12))


class HandTestModeTests(unittest.IsolatedAsyncioTestCase):
    def make_desk(self, runner=None, *, camera_on=True):
        desk = Desk(session_runner=runner)
        desk.diagnostic = desk.config_ready = True
        desk.viewers = 1
        desk._config = SimpleNamespace(memory_server_url='https://example.test',
                                       memory_user_id='fixture', memory_api_key='fixture')
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        desk.analysis.recorder = TestRecorder(Path(directory.name))
        self.addAsyncCleanup(desk.close)
        if camera_on:
            desk.gesture = DeskCamera()
            desk.camera_source = 'real'
            desk.gesture.frames.append(frame(desk.gesture))
        return desk

    async def test_idle_hand_selection_is_local_and_scene_return_clears_stops(self):
        desk = self.make_desk()
        with patch.object(desk, '_real_session', new=AsyncMock()) as voice, \
             patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock()) as inference:
            self.assertEqual(desk.camera_test_mode, 'scene')
            self.assertFalse(desk.hand_mode)
            self.assertTrue(desk.analysis.eligible())
            await desk.command(dict(type='camera_test_mode', mode='hand'))
            state = desk.snapshot()
            self.assertEqual(state['camera_test_mode'], 'hand')
            self.assertEqual(state['camera_mode'], 'hand')
            self.assertTrue(state['camera_hand_enabled'])
            self.assertFalse(state['active'])
            self.assertFalse(state['camera_can_analyze'])
            self.assertIsNone(desk.session_task)
            self.assertFalse(desk.analysis.eligible())
            self.assertFalse(desk.analysis.enabled)
            desk.gesture.frames.append(frame(desk.gesture))
            desk.gesture.press()
            self.assertFalse(desk.gesture.events.empty())
            for _ in range(3):
                desk.analysis.tick()
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analyze', scenario='휴식'))
            voice.assert_not_awaited()
            inference.assert_not_awaited()
            epoch = desk.gesture._hand_epoch
            await desk.command(dict(type='camera_test_mode', mode='scene'))
            self.assertGreater(desk.gesture._hand_epoch, epoch)
            self.assertEqual(desk.snapshot()['camera_mode'], 'scene')
            self.assertFalse(desk.gesture.hand_enabled)
            self.assertTrue(desk.gesture.events.empty())
            self.assertIsNone(desk.gesture.latest_frame())
            self.assertIsNone(desk.analysis.photo_round)

    async def test_opening_camera_uses_saved_idle_choice_without_starting_test(self):
        for preference in ('scene', 'hand'):
            with self.subTest(preference=preference):
                desk = self.make_desk(camera_on=False)
                await desk.command(dict(type='camera_test_mode', mode=preference))
                camera = DeskCamera()
                camera.start = Mock()
                with patch('pc_test_app.camera.DeskCamera', return_value=camera), \
                     patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock()) as inference:
                    await desk.command(dict(type='camera', source='real', index=0))
                    camera.start.assert_called_once()
                    self.assertIs(desk.gesture, camera)
                    self.assertEqual(camera.hand_enabled, preference == 'hand')
                    self.assertEqual(desk.snapshot()['camera_mode'], preference)
                    self.assertFalse(desk.analysis.manual_pending)
                    self.assertIsNone(desk.analysis.work)
                    self.assertIsNone(desk.session_task)
                    inference.assert_not_awaited()
                await desk.close()

    async def test_voice_overrides_then_restores_both_idle_choices_with_fresh_epoch(self):
        for preference in ('scene', 'hand'):
            with self.subTest(preference=preference):
                finish = asyncio.Event()
                async def runner(desk):
                    desk.ui.update(mode='speaking')
                    await finish.wait()
                desk = self.make_desk(runner)
                await desk.command(dict(type='camera_test_mode', mode=preference))
                camera = desk.gesture
                camera.events.put_nowait(time.monotonic())
                old_epoch = camera._hand_epoch
                await desk.command(dict(type='start'))
                self.assertTrue(camera.hand_enabled)
                self.assertGreater(camera._hand_epoch, old_epoch)
                self.assertTrue(camera.events.empty())
                await asyncio.sleep(0)
                self.assertEqual(desk.snapshot()['camera_mode'], 'hand')
                self.assertEqual(desk.camera_test_mode, preference)
                self.assertTrue(desk.active)
                with self.assertRaises(ValueError):
                    await desk.command(dict(type='camera_test_mode', mode='scene'))
                with self.assertRaises(ValueError):
                    await desk.command(dict(type='reset_hand_test'))
                voice_epoch = camera._hand_epoch
                camera.press()
                camera.frames.append(frame(camera))
                finish.set()
                await desk.session_task
                await asyncio.sleep(0)
                self.assertFalse(desk.active)
                self.assertEqual(desk.snapshot()['camera_mode'], preference)
                self.assertEqual(camera.hand_enabled, preference == 'hand')
                self.assertGreater(camera._hand_epoch, voice_epoch)
                self.assertTrue(camera.events.empty())
                self.assertFalse(camera.take_stop())
                self.assertIsNone(camera.latest_frame())
                self.assertIsNone(desk.analysis.photo_round)
                self.assertFalse(desk.analysis.manual_pending)
                await desk.close()

    async def test_voice_cancelled_before_first_run_restores_idle_preference(self):
        for preference in ('scene', 'hand'):
            with self.subTest(preference=preference):
                runner = AsyncMock()
                desk = self.make_desk(runner)
                await desk.command(dict(type='camera_test_mode', mode=preference))
                desk.start_session()
                epoch = desk.gesture._hand_epoch
                desk.gesture.press()
                desk.session_task.cancel()
                await asyncio.gather(desk.session_task, return_exceptions=True)
                await asyncio.sleep(0)
                runner.assert_not_awaited()
                self.assertEqual(desk.snapshot()['camera_mode'], preference)
                self.assertEqual(desk.gesture.hand_enabled, preference == 'hand')
                self.assertGreater(desk.gesture._hand_epoch, epoch)
                self.assertTrue(desk.gesture.events.empty())
                self.assertEqual(desk.ui.state['mode'], 'idle')
                await desk.close()

    async def test_reset_discards_previous_hand_feedback_and_queued_stop(self):
        desk = self.make_desk()
        await desk.command(dict(type='camera_test_mode', mode='hand'))
        camera = desk.gesture
        camera.frames.append(frame(camera))
        camera.press()
        self.assertIsNotNone(desk.hand_preview())
        epoch = camera._hand_epoch
        await desk.command(dict(type='reset_hand_test'))
        self.assertGreater(camera._hand_epoch, epoch)
        self.assertTrue(camera.hand_enabled)
        self.assertTrue(camera.events.empty())
        self.assertIsNone(camera.latest_frame())
        self.assertIsNone(desk.hand_preview())
        self.assertFalse(desk.active)
        self.assertFalse(desk.analysis.manual_pending)

    async def test_invalid_commands_rejected_without_changing_mode(self):
        desk = self.make_desk()
        for mode in (None, 'hands', True, {}, []):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                await desk.command(dict(type='camera_test_mode', mode=mode))
        self.assertEqual(desk.camera_test_mode, 'scene')
        with self.assertRaises(ValueError):
            await desk.command(dict(type='reset_hand_test'))
        desk.diagnostic = False
        with self.assertRaises(ValueError):
            await desk.command(dict(type='camera_test_mode', mode='hand'))
        desk.diagnostic = True
        await desk.stop_camera()
        await desk.command(dict(type='camera_test_mode', mode='hand'))
        with self.assertRaises(ValueError):
            await desk.command(dict(type='reset_hand_test'))

    async def test_active_trial_or_draining_http_blocks_mode_change_and_reset(self):
        desk = self.make_desk()
        await desk.command(dict(type='analyze', scenario='휴식'))
        self.assertTrue(desk.analysis.trial_active)
        with self.assertRaises(ValueError):
            await desk.command(dict(type='camera_test_mode', mode='hand'))
        self.assertEqual(desk.camera_test_mode, 'scene')
        self.assertTrue(desk.analysis.trial_active)
        await desk.command(dict(type='cancel_analysis'))
        await desk.command(dict(type='camera_test_mode', mode='hand'))
        finish = asyncio.Event()
        desk.analysis.work = asyncio.create_task(finish.wait())
        try:
            self.assertTrue(desk.analysis.busy)
            with self.assertRaises(ValueError):
                await desk.command(dict(type='camera_test_mode', mode='scene'))
            with self.assertRaises(ValueError):
                await desk.command(dict(type='reset_hand_test'))
            self.assertEqual(desk.camera_test_mode, 'hand')
        finally:
            finish.set()
            await desk.analysis.work


class HandPreviewTests(unittest.TestCase):
    def test_endpoint_pairs_image_landmarks_age_and_rejects_other_modes_or_origins(self):
        desk = Desk()
        desk.diagnostic = True
        camera = DeskCamera()
        camera.start = Mock()
        desk.gesture, desk.camera_source = camera, 'real'
        with TestClient(create_app(desk, configure=False), base_url='http://127.0.0.1:18768') as client:
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            client.portal.call(desk.command, dict(type='camera_test_mode', mode='hand'))
            first = frame(camera, payload=b'old-frame', point_x=.1)
            second = frame(camera, payload=b'latest-frame', point_x=.9)
            camera.frames.extend((first, second))
            response = client.get('/api/hand-preview')
            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body['jpeg'], second['jpeg'])
            self.assertEqual(body['captured_at'], second['captured_at'])
            self.assertEqual(body['hand_diagnostics']['landmarks'][0]['x'], .9)
            self.assertEqual(body['hand_diagnostics']['mode_id'], camera._hand_epoch)
            self.assertGreaterEqual(body['age_s'], 0)
            self.assertLess(body['age_s'], 1)
            self.assertNotIn('signature', body)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(client.get('/api/hand-preview', headers={'host': 'evil.test'}).status_code, 403)
            self.assertEqual(client.get('/api/hand-preview', headers={'origin': 'https://evil.test'}).status_code, 403)
            camera.frames[-1]['captured_at'] = time.monotonic()-2
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            camera.frames.append(frame(camera))
            camera.error = 'fixture camera failure'
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            camera.error = None
            camera.frames[-1]['hand_diagnostics']['mode_id'] -= 1
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            camera.frames.append(frame(camera))
            desk.diagnostic = False
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            desk.diagnostic = True
            client.portal.call(desk.command, dict(type='camera_test_mode', mode='scene'))
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            client.portal.call(desk.stop_camera)
            self.assertEqual(client.get('/api/hand-preview').status_code, 204)
            camera.start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
