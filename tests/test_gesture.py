from __future__ import annotations

import io
import importlib.util
import math
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))

from gesture.gestures.stop_sign import detect_stop_sign, classify_stop_pose, palm_facing_score
from gesture.stability import StopGate
from gesture_input import GestureInput


def open_hand():
    points = [(320, 440)] * 21
    points[2:5] = [(280, 380), (220, 375), (160, 365)]
    for mcp, x in ((5, 300), (9, 340), (13, 380), (17, 420)):
        points[mcp] = (x, 340)
        points[mcp + 1] = (x, 240)
        points[mcp + 2] = (x, 180)
        points[mcp + 3] = (x, 140)
    # A naturally bent index (~151 degrees), not an artificially rigid hand.
    points[6], points[8] = (270, 240), (290, 140)
    return points


class StopDetectorTests(unittest.TestCase):
    def test_open_hand_and_aspect_ratio_correction(self):
        pixels = open_hand()
        baseline = detect_stop_sign(pixels)
        self.assertTrue(baseline.detected)
        for width, height in ((640, 480), (1280, 720), (720, 1280)):
            normalized = [(x / width, y / height) for x, y in pixels]
            corrected = detect_stop_sign(normalized, image_size=(width, height))
            self.assertTrue(corrected.detected)
            self.assertEqual(corrected.measurements, baseline.measurements)

    def test_folded_finger_and_invalid_landmarks(self):
        for index, point in ((8, (310, 370)), (10, (float('nan'), 1))):
            points = open_hand()
            points[index] = point
            self.assertFalse(detect_stop_sign(points).detected)
        self.assertFalse(detect_stop_sign([]).detected)
        self.assertFalse(detect_stop_sign([None] * 21).detected)
        self.assertFalse(detect_stop_sign([(0.5, 0.5)] * 21, image_size=(640, 480)).detected)

    def test_thumb_posture_does_not_change_detection(self):
        baseline = detect_stop_sign(open_hand())
        for thumb in ([(300, 350)] * 4, [(200, 380), (150, 360), (100, 340), (50, 320)]):
            points = open_hand()
            points[1:5] = thumb
            self.assertEqual(detect_stop_sign(points), baseline)

    def test_relaxed_joined_and_splayed_fingers_are_allowed(self):
        for offsets, expected in (((-10, 0, 10, 20), True),
                                  ((-70, -20, 30, 80), True),
                                  ((-80, 0, 0, 0), True)):
            points = open_hand()
            for mcp, offset in zip((5, 9, 13, 17), offsets):
                # Straight fingers diverging gradually from their bases.
                x = points[mcp][0]
                for joint, fraction in ((1, .5), (2, .8), (3, 1)):
                    points[mcp + joint] = (x + offset * fraction, points[mcp + joint][1])
            self.assertEqual(detect_stop_sign(points).detected, expected, offsets)

    def test_rotation_mirroring_scale_and_different_finger_lengths(self):
        points = open_hand()
        points[20] = (420, 205)  # Shorter little finger must not look spread.
        for angle in (0, .7, 1.8, 3.14):
            c, s = math.cos(angle), math.sin(angle)
            for scale in (.5, 2):
                for mirror in (-1, 1):
                    transformed = [(scale * (mirror*x*c-y*s) + 40,
                                    scale * (mirror*x*s+y*c) + 90) for x, y in points]
                    self.assertTrue(detect_stop_sign(transformed).detected)

    def test_hold_release_and_one_event_per_hold(self):
        gate = StopGate()
        self.assertEqual([gate.update(True, i / 10) for i in range(20)],
                         [False]*10 + [True] + [False]*9)
        for i in range(20, 26):
            self.assertFalse(gate.update(False, i / 10))
        self.assertEqual([gate.update(True, i / 10) for i in range(30, 45)],
                         [False]*10 + [True] + [False]*4)

    def test_flicker_stale_timestamp_and_long_gap_do_not_trigger(self):
        gate = StopGate()
        for at, detected in ((0, True), (.4, True), (.6, False), (.7, True),
                             (.9, True), (1.5, True), (1.4, True), (float('nan'), True),
                             (1.7, True), (2, True), (2.4, True)):
            self.assertFalse(gate.update(detected, at))
        self.assertTrue(gate.update(True, 2.5))

    def test_palm_back_unknown_handedness_and_mirror(self):
        points = [(x/640,y/480) for x,y in open_hand()]
        self.assertTrue(classify_stop_pose(points,'Left',image_size=(640,480)).detected)
        self.assertEqual(classify_stop_pose(points,'Right',image_size=(640,480)).reason, '손등 방향')
        self.assertFalse(classify_stop_pose(points,'',image_size=(640,480)).detected)
        mirrored = [(1-x,y) for x,y in points]
        self.assertTrue(classify_stop_pose(mirrored,'Right',image_size=(640,480)).detected)
        self.assertFalse(classify_stop_pose(mirrored,'Left',image_size=(640,480)).detected)
        scores = [palm_facing_score([(x/w,y/h) for x,y in open_hand()], 'Left', w/h)
                  for w,h in ((640,480),(1280,720),(720,1280))]
        for value in scores:
            self.assertAlmostEqual(value,scores[0])

    def test_four_fingertips_boundary_and_thumb_exclusion(self):
        points = [(x/640,y/480) for x,y in open_hand()]
        points[1:5] = [(-.5,1.5)]*4
        self.assertTrue(classify_stop_pose(points,'Left',image_size=(640,480)).detected)
        shift = .99-points[20][0]
        clipped = [(x+shift,y) for x,y in points]
        self.assertFalse(classify_stop_pose(clipped,'Left',image_size=(640,480)).detected)
        inside = [(x-.01,y) for x,y in clipped]
        self.assertTrue(classify_stop_pose(inside,'Left',image_size=(640,480)).detected)


class GestureInputTests(unittest.TestCase):
    def test_display_tracks_fresh_frames_stop_and_disconnect(self):
        source = GestureInput()
        self.assertEqual(source.display_state(), 'starting')
        with patch('gesture_input.time.monotonic', return_value=10):
            for hand, opened, expected in ((False, False, 'ready'), (True, False, 'hand'), (True, True, 'open')):
                source._status = (9.9, hand, opened)
                self.assertEqual(source.display_state(), expected)
            source._last_stop = 9.8
            self.assertEqual(source.display_state(), 'stop')
            source._status = (8, True, True)
            self.assertEqual(source.display_state(), 'stale')
            source.error = 'camera lost'
            self.assertEqual(source.display_state(), 'error')
        source.close()
        self.assertEqual(source.display_state(), 'off')

    def test_disabled_by_default_and_profile_camera(self):
        # config imports dotenv lazily; isolate this unit test from the deployed .env.
        with patch('dotenv.load_dotenv'), patch.dict('os.environ', {}, clear=True):
            self.assertIsNone(GestureInput.from_env())
        with patch.dict('os.environ', {'MINDMATE_GESTURE_ENABLED': 'true'}, clear=True):
            self.assertIn('picamera2', GestureInput.from_env(profile_name='pi').command)
            self.assertIn('opencv', GestureInput.from_env(profile_name='pc').command)

    def test_stale_future_and_previous_output_events_are_dropped(self):
        source = GestureInput()
        with patch('gesture_input.time.monotonic', return_value=10):
            for at, cutoff, expected in ((9, 0, False), (11, 0, False),
                                         (9.8, 9.9, False), (9.9, 9.8, True)):
                source.events.put(at)
                self.assertEqual(source.take_stop(not_before=cutoff), expected)
                self.assertFalse(source.take_stop())

    def test_worker_protocol_is_bounded_and_reports_failure(self):
        source = GestureInput()
        source.process = SimpleNamespace(stdout=io.StringIO(
            'not json\n[]\n{"type":"stop","captured_at":"nan"}\n'
            '{"type":"stop","captured_at":1}\n{"type":"stop","captured_at":2}\n'
            '{"type":"error","message":"no camera"}\n'))
        source._read()
        self.assertEqual(source.events.qsize(), 1)
        self.assertEqual(source.events.get(), 2)
        self.assertEqual(source.error, 'no camera')

    def test_subprocess_event_and_cleanup_without_camera(self):
        source = GestureInput()
        source.command = [sys.executable, '-u', '-c',
                          'import json,time; print(json.dumps(dict(type="stop", captured_at=time.monotonic())), flush=True); time.sleep(10)']
        try:
            source.start()
            deadline = time.monotonic() + 2
            while source.events.empty() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(source.take_stop())
        finally:
            source.close()
        self.assertIsNotNone(source.process.poll())
        self.assertFalse(source.reader.is_alive())


class LandmarkProcessorTests(unittest.TestCase):
    def test_rgb_jpeg_timestamp_and_bad_frame_validation_without_model(self):
        import numpy as np
        from PIL import Image

        detector = Mock()
        detector.detect_for_video.return_value = SimpleNamespace(hand_landmarks=[
            [SimpleNamespace(x=x / 640, y=y / 480, z=0) for x, y in open_hand()]],
            handedness=[[SimpleNamespace(category_name='Left')]])
        fake_mp = SimpleNamespace(ImageFormat=SimpleNamespace(SRGB='rgb'), Image=Mock(),
            tasks=SimpleNamespace(BaseOptions=Mock(), vision=SimpleNamespace(
                HandLandmarker=SimpleNamespace(create_from_options=Mock(return_value=detector)),
                HandLandmarkerOptions=Mock(), RunningMode=SimpleNamespace(VIDEO='video'))))
        spec = importlib.util.spec_from_file_location('isolated_landmark_processor', ROOT / 'gesture/landmark_processor.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'mediapipe': fake_mp}):
            spec.loader.exec_module(module)
        processor = module.LandmarkProcessor('fake-model')
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        self.assertTrue(processor.process_rgb(frame, 100)['stop']['detected'])
        jpeg = io.BytesIO()
        Image.fromarray(frame).save(jpeg, format='JPEG')
        self.assertTrue(processor.process(jpeg.getvalue(), 200)['stop']['detected'])
        for bad in (True, -1, 200):
            with self.assertRaises(ValueError):
                processor.process_rgb(frame, bad)
        for bad_frame in (np.zeros((10, 10)), np.zeros((10, 10, 4), dtype=np.uint8),
                          np.zeros((1281, 10, 3), dtype=np.uint8)):
            with self.assertRaises(ValueError):
                processor.process_rgb(bad_frame, 300)
        with self.assertRaises(ValueError):
            processor.process(b'not jpeg', 300)
        detector.detect_for_video.return_value = SimpleNamespace(hand_landmarks=[])
        self.assertFalse(processor.process_rgb(frame, 400)['stop']['detected'])
        processor.close()
        detector.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
