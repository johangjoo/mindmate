"""Pi camera field of view and clipped-hand feedback; no camera or model loads."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

from gesture import picamera_capture
from gesture.gestures.stop_sign import classify_stop_pose
from gesture.worker import HandInference
import gesture_input
from test_gesture import open_hand


class PiCameraFieldOfViewTests(unittest.TestCase):
    def camera(self, models):
        camera = Mock(spec=['global_camera_info', 'create_video_configuration', 'configure'])
        camera.global_camera_info.return_value = [{'Model': model} for model in models]
        return camera

    def test_imx219_keeps_full_sensor_mode_and_640_by_480_preview(self):
        camera = self.camera(['imx219'])
        picamera_capture.configure_camera(camera, 0)
        camera.create_video_configuration.assert_called_once_with(
            sensor={'output_size': (1640, 1232)},
            main={'size': (640, 480), 'format': 'BGR888'},
            buffer_count=2, controls={'FrameRate': 10})
        camera.configure.assert_called_once_with(camera.create_video_configuration.return_value)

    def test_selected_camera_index_determines_sensor_mode(self):
        for models, index, expected in [(['imx708', 'imx219'], 1, True),
                                        (['imx219', 'imx708'], 1, False)]:
            with self.subTest(models=models, index=index):
                camera = self.camera(models)
                picamera_capture.configure_camera(camera, index)
                kwargs = camera.create_video_configuration.call_args.kwargs
                self.assertEqual('sensor' in kwargs, expected)
                if expected:
                    self.assertEqual(kwargs['sensor'], {'output_size': (1640, 1232)})
                camera.configure.assert_called_once_with(camera.create_video_configuration.return_value)

    def test_other_models_keep_default_sensor_selection(self):
        for model in ('imx708', 'ov5647', 'unknown'):
            with self.subTest(model=model):
                camera = self.camera([model])
                picamera_capture.configure_camera(camera, 0)
                camera.create_video_configuration.assert_called_once_with(
                    main={'size': (640, 480), 'format': 'BGR888'},
                    buffer_count=2, controls={'FrameRate': 10})


class ClippedPoseTests(unittest.TestCase):
    def points(self):
        return [(x / 640, y / 480) for x, y in open_hand()]

    def test_visible_open_palm_has_no_clipped_flag(self):
        result = classify_stop_pose(self.points(), 'Left', image_size=(640, 480))
        self.assertTrue(result.detected)
        self.assertFalse(result.measurements.get('clipped', False))

    def test_boundary_rejection_reports_clipped_without_accepting_stop(self):
        points = self.points()
        shift = .99 - points[20][0]
        for offset in (shift, shift + .1):
            with self.subTest(offset=offset):
                result = classify_stop_pose([(x + offset, y) for x, y in points],
                                            'Left', image_size=(640, 480))
                self.assertFalse(result.detected)
                self.assertIs(result.measurements.get('clipped'), True)
        inside = classify_stop_pose([(x + shift - .01, y) for x, y in points],
                                    'Left', image_size=(640, 480))
        self.assertTrue(inside.detected)
        self.assertFalse(inside.measurements.get('clipped', False))

    def test_thumb_outside_frame_is_not_marked_clipped(self):
        points = self.points()
        points[1:5] = [(-.5, 1.5)] * 4
        result = classify_stop_pose(points, 'Left', image_size=(640, 480))
        self.assertTrue(result.detected)
        self.assertFalse(result.measurements.get('clipped', False))


class HandInferenceFeedbackTests(unittest.TestCase):
    def test_clipped_state_resets_and_process_keeps_three_boolean_contract(self):
        processor = Mock()
        with patch.dict(os.environ, {'MINDMATE_GESTURE_HOLD_SECONDS': '0.6'}):
            hands = HandInference(lambda: processor)
        try:
            for at, clipped in ((10, True), (10.1, False)):
                processor.process_rgb.return_value = {
                    'landmarks': [1], 'stop': {'detected': False, 'measurements': {'clipped': clipped}}}
                with patch('gesture.worker.time.monotonic', return_value=at):
                    result = hands.process('synthetic-frame', at, True, 1)
                self.assertEqual(result, (True, False, False))
                self.assertIs(hands.clipped, clipped)
        finally:
            hands.close()

    def test_disabled_hands_clear_clipped_feedback(self):
        processor = Mock()
        processor.process_rgb.return_value = {
            'landmarks': [1], 'stop': {'detected': False, 'measurements': {'clipped': True}}}
        with patch.dict(os.environ, {'MINDMATE_GESTURE_HOLD_SECONDS': '0.6'}):
            hands = HandInference(lambda: processor)
        try:
            with patch('gesture.worker.time.monotonic', return_value=10):
                hands.process('synthetic-frame', 10, True, 1)
            self.assertIs(hands.clipped, True)
            self.assertEqual(hands.process('synthetic-frame', 10.1, False, 2), (False, False, False))
            self.assertIs(hands.clipped, False)
            processor.close.assert_called_once()
        finally:
            hands.close()


class GestureStatusFeedbackTests(unittest.TestCase):
    def read_states(self, events, *, error=None):
        states = []
        source = gesture_input.GestureInput()
        source.error = error

        def status_lines():
            for event in events:
                yield json.dumps({'type': 'status', 'captured_at': 50,
                                  'hand': True, 'open_hand': False, **event}) + '\n'
                # Observe while the fake worker is alive, before intentional EOF.
                states.append(source.display_state())

        source.process = SimpleNamespace(stdout=status_lines())
        with patch.object(gesture_input.time, 'monotonic', return_value=50):
            source._read()
        return states

    def test_boolean_clipped_status_is_visible_and_clears_on_next_status(self):
        self.assertEqual(self.read_states([{'clipped': True}, {'clipped': False}, {}]),
                         ['clipped', 'hand', 'hand'])

    def test_non_boolean_clipped_values_do_not_claim_clipped_hand(self):
        self.assertEqual(self.read_states([{'clipped': value} for value in ('true', 1, None, [])]),
                         ['hand'] * 4)

    def test_stale_frame_and_worker_error_take_precedence_over_clipped(self):
        self.assertEqual(self.read_states([{'captured_at': 48, 'clipped': True}]), ['stale'])
        self.assertEqual(self.read_states([{'clipped': True}], error='camera missing'), ['error'])


if __name__ == '__main__':
    unittest.main()
