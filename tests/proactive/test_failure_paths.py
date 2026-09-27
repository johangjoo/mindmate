"""발화 제한과 장치 오류에서 기존 테스트가 놓친 경계 조건."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))

from app.hardware import SoundDeviceMicrophone
from app.models import ActionType, Trigger
from app.policy import InterventionPolicy
from app.reasoning import SituationComposer
from app.state import TemporalState
from app.devices import SensorSource
from app.avatar.input import InputWorkers
from test_devices import SETTINGS, FakeCamera, FakeHardware, FakeMicrophone, FakeVisualPerceptor, FakeAudioPerceptor


class AvatarInputFailureTests(unittest.TestCase):
    def test_worker_error_keeps_traceback_and_stops_inputs(self):
        workers = InputWorkers(ROOT, None, None, None)

        def read_failed():
            raise RuntimeError("camera disconnected")

        workers.guard("camera", read_failed)
        error = workers.error.get()
        self.assertTrue(workers.stop.is_set())
        self.assertEqual(error["worker"], "camera")
        self.assertIn("read_failed", error["traceback"])
        self.assertIn("RuntimeError: camera disconnected", error["traceback"])

    def test_shutdown_error_does_not_replace_original_failure(self):
        workers = InputWorkers(ROOT, None, None, None)
        workers.guard("camera", Mock(side_effect=RuntimeError("read failed")))
        workers.guard("audio", Mock(side_effect=OSError("cleanup failed")))
        self.assertEqual(workers.error.get()["message"], "camera: RuntimeError: read failed")


class PolicyBoundaryTests(unittest.TestCase):
    def decide(self, kind, now, state, memory=None):
        triggers = [Trigger(kind, 0.9, [])]
        return InterventionPolicy(900).decide(
            SituationComposer().compose(triggers), triggers, state, memory or {}, now,
        )

    def test_disabled_break_reminder_has_no_spoken_text(self):
        result = self.decide("long_work", datetime.now(), TemporalState(),
                             {"preferences": {"allow_break_reminders": False}})
        self.assertEqual(result.action, ActionType.WAIT)
        self.assertIsNone(result.utterance)

    def test_other_message_does_not_reset_same_kind_cooldown(self):
        now, state = datetime.now(), TemporalState()
        self.decide("possible_fatigue", now, state)
        self.decide("musical_behavior", now + timedelta(seconds=1), state)
        result = self.decide("possible_fatigue", now + timedelta(seconds=2), state)
        self.assertEqual(result.action, ActionType.WAIT)
        self.assertIsNone(result.utterance)

    def test_same_kind_is_allowed_at_cooldown_boundary(self):
        now, state = datetime.now(), TemporalState()
        self.decide("possible_fatigue", now, state)
        self.assertEqual(self.decide("possible_fatigue", now + timedelta(seconds=899), state).action, ActionType.WAIT)
        self.assertEqual(self.decide("possible_fatigue", now + timedelta(seconds=900), state).action, ActionType.ASK)


class DeviceFailureTests(unittest.TestCase):
    def source(self, hardware):
        return SensorSource(SETTINGS, hardware=hardware, visual=FakeVisualPerceptor(),
                            audio=FakeAudioPerceptor(), sleep=lambda _: None)

    def test_microphone_start_failure_closes_created_stream(self):
        stream = Mock()
        stream.start.side_effect = OSError("start failed")
        sd = SimpleNamespace(check_input_settings=Mock(), InputStream=Mock(return_value=stream))
        with patch.dict(sys.modules, {"sounddevice": sd}):
            with self.assertRaises(OSError):
                SoundDeviceMicrophone(2, 16000, 0.5, lambda _: None)
        stream.close.assert_called_once()

    def test_microphone_stop_failure_still_closes_stream(self):
        microphone = SoundDeviceMicrophone.__new__(SoundDeviceMicrophone)
        microphone._stream = Mock()
        microphone._stream.stop.side_effect = OSError("stop failed")
        with self.assertRaises(OSError):
            microphone.close()
        microphone._stream.close.assert_called_once()

    def test_camera_close_failure_still_closes_microphone(self):
        camera, microphone = FakeCamera(["frame"]), FakeMicrophone()
        camera.close = Mock(side_effect=OSError("close failed"))
        stream = self.source(FakeHardware(camera, microphone)).stream()
        next(stream)
        with self.assertRaises(OSError):
            stream.close()
        self.assertTrue(microphone.closed)

    def test_interrupt_during_microphone_open_closes_camera(self):
        camera = FakeCamera(["frame"])
        stream = self.source(FakeHardware(camera, microphone_error=KeyboardInterrupt())).stream()
        with self.assertRaises(KeyboardInterrupt):
            next(stream)
        self.assertTrue(camera.closed)


if __name__ == "__main__":
    unittest.main()
