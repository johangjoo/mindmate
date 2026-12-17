import base64
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from gesture.worker import HandInference
from gesture_input import GestureInput
from pc_test_app.camera import DeskCamera


def points():
    return [dict(x=.2+i*.01, y=.3+i*.01, z=-.01*i) for i in range(21)]


def telemetry(**changes):
    data = dict(mode_id=1, width=640, height=480, landmarks=points(), candidate=True,
                latched=False, hold_s=.5, hold_target_s=1.0, stop_count=0,
                last_stop_at=None, reason='손바닥 조건 통과', processing_ms=12.5)
    data.update(changes)
    return data


def frame(at=100.5, **changes):
    data = dict(type='frame', captured_at=at, timestamp=1700000000+at,
                jpeg=base64.b64encode(b'\xff\xd8raw-unannotated-jpeg\xff\xd9').decode('ascii'),
                signature=[0]*64, hand_diagnostics=telemetry())
    data.update(changes)
    return data


class HandInferenceTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.rgb = np.zeros((480, 640, 3), dtype=np.uint8)
        self.processor = Mock()
        self.hands = HandInference(lambda: self.processor)
        self.addCleanup(self.hands.close)

    def sample(self, at, detected=True, *, epoch=1, now=None, present=True):
        self.processor.process_rgb.return_value = dict(landmarks=points() if present else [],
            stop=dict(detected=detected, reason='원본 판정 이유'), processing_ms=12.5)
        with patch('gesture.worker.time.monotonic', return_value=at if now is None else now):
            result = self.hands.process(self.rgb, at, True, epoch)
            diagnostics = self.hands.diagnostics_for(self.rgb, at, True, epoch)
        return result, diagnostics

    def test_hold_latch_and_counter_follow_actual_gate_without_consuming_stop(self):
        for at in (100, 100.25, 100.5, 100.75, 100.99):
            result, diag = self.sample(at)
            self.assertEqual(result, (True, True, False))
            self.assertEqual(diag['hold_s'], round(at-100, 3))
            self.assertFalse(diag['latched'])
            self.assertEqual(diag['stop_count'], 0)
        result, diag = self.sample(101)
        self.assertTrue(result[2])
        self.assertTrue(diag['latched'])
        self.assertEqual(diag['hold_s'], 1.0)
        self.assertEqual(diag['stop_count'], 1)
        self.assertEqual(diag['last_stop_at'], 101)
        for at in (101.2, 101.5):
            result, diag = self.sample(at)
            self.assertFalse(result[2])
            self.assertEqual(diag['hold_s'], 1.0)
            self.assertEqual(diag['stop_count'], 1)
        for at in (101.6, 102.01):
            result, diag = self.sample(at, False, present=False)
            self.assertEqual(diag['reason'], '손 감지 안 됨')
            self.assertEqual(diag['landmarks'], [])
            self.assertFalse(diag['candidate'])
            self.assertEqual(diag['hold_s'], 0)
        self.assertFalse(diag['latched'])
        for at in (102.1, 102.5, 102.9, 103.11):
            result, diag = self.sample(at)
        self.assertTrue(result[2])
        self.assertEqual(diag['stop_count'], 2)

    def test_telemetry_is_same_raw_frame_epoch_and_original_reason(self):
        original = self.rgb.copy()
        _, diag = self.sample(100)
        self.processor.process_rgb.assert_called_once_with(self.rgb, 100000)
        np.testing.assert_array_equal(self.rgb, original)
        self.assertEqual((diag['width'], diag['height']), (640, 480))
        self.assertEqual(diag['reason'], '원본 판정 이유')
        self.assertEqual(diag['processing_ms'], 12.5)
        with patch('gesture.worker.time.monotonic', return_value=100):
            self.assertIsNone(self.hands.diagnostics_for(self.rgb.copy(), 100, True, 1))
            self.assertIsNone(self.hands.diagnostics_for(self.rgb, 100.1, True, 1))
            self.assertIsNone(self.hands.diagnostics_for(self.rgb, 100, True, 2))
            self.assertIsNone(self.hands.diagnostics_for(self.rgb, 100, False, 1))
            diag['landmarks'][0]['x'] = 99
            self.assertEqual(self.hands.diagnostics_for(self.rgb, 100, True, 1)['landmarks'][0]['x'], .2)

    def test_stale_inference_and_gap_never_claim_sustained_hold(self):
        self.sample(100)
        self.sample(100.5)
        result, diag = self.sample(101.01)
        self.assertFalse(result[2])
        self.assertEqual(diag['hold_s'], 0)
        result, diag = self.sample(101.4, now=102.1)
        self.assertFalse(result[2])
        self.assertIsNone(diag)
        self.assertIsNone(self.hands.gate.started_at)

    def test_off_and_epoch_restart_clear_counter_latch_and_overlay(self):
        for at in (100, 100.5, 101):
            self.sample(at)
        self.assertEqual(self.hands.stop_count, 1)
        result, diag = self.sample(101.1, epoch=2)
        self.assertFalse(result[2])
        self.assertEqual(diag['hold_s'], 0)
        self.assertEqual(diag['stop_count'], 0)
        self.assertIsNone(diag['last_stop_at'])
        self.assertFalse(diag['latched'])
        count = self.processor.process_rgb.call_count
        self.assertEqual(self.hands.process(self.rgb, 101.2, False, 3), (False, False, False))
        self.assertEqual(self.processor.process_rgb.call_count, count)
        self.processor.close.assert_called_once()
        self.assertIsNone(self.hands.diagnostics_for(self.rgb, 101.2, False, 3))

    def test_minimal_legacy_processor_mock_keeps_return_tuple(self):
        self.processor.process_rgb.return_value = dict(landmarks=[1], stop=dict(detected=True))
        with patch('gesture.worker.time.monotonic', return_value=100):
            self.assertEqual(self.hands.process('legacy-frame', 100, True, 0), (True, True, False))
            self.assertIsNone(self.hands.diagnostics_for('legacy-frame', 100, True, 0))

    def test_nonsharing_worker_can_disable_overlay_without_changing_stop_gate(self):
        self.hands.diagnostics_enabled = False
        for at in (100, 100.5, 101):
            result, diagnostics = self.sample(at)
            self.assertIsNone(diagnostics)
        self.assertEqual(result, (True, True, True))
        self.assertEqual(self.hands.stop_count, 1)


class HandPreviewTests(unittest.TestCase):
    def setUp(self):
        self.camera = DeskCamera()
        self.camera.share_frames = True
        with patch('gesture_input.time.monotonic', return_value=100):
            self.camera.set_hand_enabled(True)

    def preview(self, item=None, now=100.6):
        if item is not None:
            self.camera.frames.clear()
            self.camera.frames.append(item)
        with patch('gesture_input.time.monotonic', return_value=now):
            return self.camera.hand_preview()

    def test_returns_raw_jpeg_and_detached_current_overlay_without_consuming_stop(self):
        item = frame()
        self.camera.events.put_nowait(100.5)
        result = self.preview(item)
        self.assertEqual(result['jpeg'], item['jpeg'])
        self.assertEqual(result['hand_diagnostics'], item['hand_diagnostics'])
        self.assertEqual(set(result), {'captured_at', 'timestamp', 'jpeg', 'hand_diagnostics'})
        result['hand_diagnostics']['landmarks'][0]['x'] = 3
        self.assertEqual(self.preview()['hand_diagnostics']['landmarks'][0]['x'], .2)
        with patch('gesture_input.time.monotonic', return_value=100.6):
            self.assertTrue(self.camera.take_stop())

    def test_off_stale_future_wrong_epoch_and_pre_switch_frame_rejected(self):
        self.assertIsNone(self.preview(frame(), now=101.501))
        self.assertIsNone(self.preview(frame(at=100.7), now=100.6))
        self.assertIsNone(self.preview(frame(hand_diagnostics=telemetry(mode_id=0))))
        self.assertIsNone(self.preview(frame(at=99.9), now=100.6))
        with patch('gesture_input.time.monotonic', return_value=100.6):
            self.camera.set_hand_enabled(False)
        self.assertIsNone(self.preview(frame()))

    def test_errors_closing_and_missing_diag_do_not_use_previous_overlay(self):
        self.assertIsNotNone(self.preview(frame()))
        item = frame(at=100.6)
        del item['hand_diagnostics']
        self.assertIsNone(self.preview(item))
        self.camera.error = 'worker failed'
        self.assertIsNone(self.preview(frame()))
        self.camera.error = None
        self.camera._closing = True
        self.assertIsNone(self.preview(frame()))

    def test_malformed_or_unbounded_diagnostics_rejected(self):
        cases = [('landmarks', [dict(x=0, y=0, z=0)]*22), ('landmarks', [{}]*21),
                 ('landmarks', [dict(x=float('nan'), y=0, z=0)]*21),
                 ('landmarks', [dict(x=5, y=0, z=0)]*21),
                 ('landmarks', [dict(x=10**1000, y=0, z=0)]*21),
                 ('landmarks', [dict(x=True, y=0, z=0)]*21),
                 ('width', 0), ('height', 1281), ('width', True),
                 ('mode_id', True), ('mode_id', -1), ('candidate', 1), ('latched', 1),
                 ('hold_s', float('inf')), ('hold_s', 1.01), ('hold_s', -.1),
                 ('hold_target_s', 3), ('stop_count', -1), ('stop_count', True),
                 ('last_stop_at', 101), ('reason', 'x'*1001), ('reason', None),
                 ('processing_ms', float('nan')), ('processing_ms', 60001)]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.assertIsNone(self.preview(frame(hand_diagnostics=telemetry(**{key: value}))))
        for jpeg in ('not base64', 'A'*800004, base64.b64encode(b'notjpeg').decode('ascii')):
            self.assertIsNone(self.preview(frame(jpeg=jpeg)))

    def test_raw_frame_path_survives_bad_overlay_and_oversized_event_is_ignored(self):
        item = frame(hand_diagnostics=telemetry(landmarks=[{}]*22))
        self.camera.process = SimpleNamespace(stdout=io.StringIO())
        def stream():
            yield json.dumps(dict(type='frame', padding='x'*850000))+'\n'
            yield json.dumps(item)+'\n'
            self.camera._closing = True  # EOF fixture is not a worker failure.
        self.camera.process.stdout = stream()
        with patch('gesture_input.time.monotonic', return_value=100.6):
            self.camera._read()
        self.camera._closing = False
        self.camera.process = None
        raw = self.camera.latest_frame()
        self.assertEqual(raw['jpeg'], item['jpeg'])
        self.assertNotIn('hand_diagnostics', raw)
        self.assertIsNone(self.preview())

    def test_frame_reader_preserves_valid_overlay_with_unmodified_jpeg(self):
        item = frame()
        def stream():
            yield json.dumps(item)+'\n'
            self.camera._closing = True
        self.camera.process = SimpleNamespace(stdout=stream())
        with patch('gesture_input.time.monotonic', return_value=100.6):
            self.camera._read()
        self.camera._closing = False
        self.camera.process = None
        self.assertEqual(self.preview()['hand_diagnostics'], item['hand_diagnostics'])
        self.assertEqual(self.preview()['jpeg'], item['jpeg'])

    def test_explicit_reset_bumps_epoch_and_clears_old_stop_without_changing_enabled(self):
        self.camera.process = SimpleNamespace(stdin=io.StringIO())
        self.camera.events.put_nowait(100.5)
        self.camera._status = (100.5, True, True)
        self.assertIsNotNone(self.preview(frame()))
        with patch('gesture_input.time.monotonic', return_value=100.6):
            self.camera.restart_hand_tracking()
        self.assertTrue(self.camera.hand_enabled)
        self.assertEqual(self.camera._hand_epoch, 2)
        self.assertTrue(self.camera.events.empty())
        self.assertIsNone(self.camera._status)
        self.assertIsNone(self.preview(now=100.7))
        message = json.loads(self.camera.process.stdin.getvalue())
        self.assertEqual(message, dict(type='hands', enabled=True, mode_id=2))
        with patch('gesture_input.time.monotonic', return_value=100.7):
            self.camera.set_hand_enabled(True)
        self.assertEqual(self.camera._hand_epoch, 2)
        self.assertIsNotNone(self.preview(frame(at=100.7, hand_diagnostics=telemetry(mode_id=2)), now=100.8))
        self.camera.process = None

    def test_pi_default_and_normal_frame_triplet_are_unchanged(self):
        default = GestureInput(camera='picamera2')
        self.assertTrue(default.hand_enabled)
        self.assertFalse(default.controllable)
        self.assertNotIn('--hand-control', default.command)
        with self.assertRaises(RuntimeError):
            default.set_hand_enabled(True, reset=True)
        self.camera.frames.extend(frame(at=t, hand_diagnostics=telemetry()) for t in (90.5, 95.5, 100.5))
        with patch('gesture_input.time.monotonic', return_value=100.6):
            triplet = self.camera.frame_triplet()
        self.assertEqual([f['captured_at'] for f in triplet], [90.5, 95.5, 100.5])
        self.assertTrue(all(f['jpeg'] == frame()['jpeg'] for f in triplet))


if __name__ == '__main__':
    unittest.main()
