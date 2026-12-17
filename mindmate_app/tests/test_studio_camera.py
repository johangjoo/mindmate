"""Local studio events with synthetic camera frames. No device or model access."""
import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gesture.worker import HandInference
from mindmate_app import camera
from gesture_input import GestureInput


JPEG = b'\xff\xd8preview\xff\xd9'


def preview_event(**changes):
    value = dict(type='studio', captured_at=100, hand=True, hold_seconds=.6,
                 progress=.5, jpeg=base64.b64encode(JPEG).decode('ascii'))
    value.update(changes)
    return value


class StudioCameraTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ui = SimpleNamespace(studio=True, state={})
        self.ui.update = self.ui.state.update
        self.camera = camera.Camera(self.ui)
        self.worker = GestureInput(studio=True)
        self.worker.share_frames = True

    async def test_camera_enable_opts_in_only_for_studio_and_disable_resets(self):
        with tempfile.TemporaryDirectory() as root, patch.object(camera, 'HOST', Path(root)), \
                patch.object(GestureInput, 'start'):
            model = Path(root) / 'gesture/models/hand_landmarker.task'
            model.parent.mkdir(parents=True)
            model.touch()
            await self.camera.enable()
            source = self.camera.worker
            self.assertIn('--studio-preview', source.command)
            with patch.object(time, 'monotonic', return_value=100):
                source._receive_studio(preview_event())
                self.camera.sample()
                self.assertEqual(self.camera.studio_preview(), JPEG)
                self.assertTrue(self.ui.state['studio_hand'])
            await self.camera.disable()
            self.assertIsNone(self.camera.studio_preview())
            self.assertIsNone(source.latest_studio())
            self.assertFalse(self.ui.state['studio_hand'])
            self.assertEqual(self.ui.state['studio_stop_progress'], 0)
            self.ui.studio = False
            self.ui.state.clear()
            await self.camera.enable()
            self.assertNotIn('--studio-preview', self.camera.worker.command)
            self.assertEqual(self.camera.studio_state(), {})
            self.assertNotIn('studio_hand', self.ui.state)
            await self.camera.disable()

    def test_annotated_frames_stay_out_of_scene_buffer_and_stop_is_single_use(self):
        self.camera.worker = self.worker
        raw = dict(type='frame', captured_at=100, timestamp=1200, signature=[25] * 64,
                   presence=dict(people=1, ok=True, at=99), jpeg='cmF3')

        def events():
            for event in (raw, dict(type='status', captured_at=100, hand=True, open_hand=True),
                          dict(type='stop', captured_at=100), preview_event(progress=1)):
                yield json.dumps(event)
            self.camera.sample()
            self.assertEqual(self.worker.latest_frame(), raw)
            self.assertEqual(len(self.worker.frames), 1)
            self.assertEqual(self.camera.studio_preview(), JPEG)
            self.assertTrue(self.ui.state['studio_stop'])
            self.assertEqual(self.ui.state['studio_stop_progress'], 1)
            self.assertEqual(self.ui.state['studio_people'], 1)
            self.assertEqual(self.ui.state['studio_hold_seconds'], .6)
            self.assertFalse(self.ui.state['studio_stop_applied'])
            self.assertTrue(self.camera.take_stop(not_before=99.9))
            self.assertFalse(self.camera.take_stop())
            self.assertTrue(self.camera.studio_state()['studio_stop_applied'])
            with patch.object(time, 'monotonic', return_value=101.6):
                self.assertFalse(self.camera.studio_state()['studio_stop_applied'])
                self.assertIsNone(self.camera.studio_preview())
                self.assertIsNone(self.camera.studio_state()['studio_people'])

        self.worker.process = SimpleNamespace(stdout=events())
        with patch.object(time, 'monotonic', return_value=100.1):
            self.worker._read()
        self.assertIsNone(self.camera.studio_preview())  # Worker EOF.

    def test_no_false_positive_on_manual_or_old_stop(self):
        self.camera.worker = self.worker
        with patch.object(time, 'monotonic', return_value=100):
            self.worker.events.put(99.8)
            self.assertFalse(self.camera.take_stop(not_before=99.9))
            self.camera.interrupt()
            self.assertTrue(self.camera.take_stop())
            self.assertFalse(self.camera.studio_state()['studio_stop_applied'])

    def test_invalid_or_stale_samples_never_claim_person_count(self):
        self.camera.worker = self.worker
        with patch.object(time, 'monotonic', return_value=100):
            self.worker._receive_studio(preview_event())
            for count, at, ok, expected in [(0, 99, True, 0), (2, 100, True, 2),
                                            (1, 97, True, None), (1, 101, True, None),
                                            (1, 99, False, None), (True, 99, True, None)]:
                self.worker.frames.append(dict(presence=dict(people=count, at=at, ok=ok)))
                self.assertEqual(self.camera.studio_state()['studio_people'], expected)
            self.worker.clear_frames()
            self.assertIsNone(self.camera.studio_preview())

    def test_ignore_bad_or_out_of_order_local_frames(self):
        with patch.object(time, 'monotonic', return_value=100):
            for fields in (dict(captured_at=98), dict(captured_at=101), dict(hold_seconds=0),
                           dict(progress=float('nan')), dict(jpeg='!'), dict(jpeg='YWJj')):
                self.worker._receive_studio(preview_event(**fields))
                self.assertIsNone(self.worker.latest_studio())
            self.worker._receive_studio(preview_event())
            self.worker._receive_studio(preview_event(captured_at=99.9, progress=.4))
            self.assertEqual(self.worker.latest_studio()['progress'], .5)

    def test_hold_progress_uses_real_stop_gate_including_release_gap_and_latch(self):
        processor = Mock()
        result = dict(landmarks=[1] * 21, stop=dict(detected=True))
        processor.process_rgb.return_value = result
        with patch.dict(os.environ, MINDMATE_GESTURE_HOLD_SECONDS='0.6'):
            hands = HandInference(lambda: processor, studio=True)
        for at, fraction, stop in ((10, 0, False), (10.3, .5, False),
                                   (11, 0, False), (11.3, .5, False),
                                   (11.61, 1, True), (11.7, 1, False)):
            with patch.object(time, 'monotonic', return_value=at):
                self.assertEqual(hands.process(None, at, True, 0)[2], stop)
                self.assertAlmostEqual(hands.hold_progress(), fraction)
        result['stop']['detected'] = False
        with patch.object(time, 'monotonic', return_value=11.8):
            hands.process(None, 11.8, True, 0)
        self.assertEqual(hands.hold_progress(), 0)
        hands.close()
        self.assertFalse(hands.landmarks)
