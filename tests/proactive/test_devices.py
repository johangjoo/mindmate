from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))

from app.devices import SensorSource, list_devices
from app.models import AudioObservation, VisualObservation


SETTINGS = {
    "camera_index": 0,
    "microphone_index": 2,
    "audio_sample_rate": 16000,
    "audio_block_seconds": 0.5,
    "video_fps": 8.0,
}


class FakeCamera:
    def __init__(self, frames=None, *, opened=True):
        self.frames = list(frames or [])
        self.opened = opened
        self.closed = False

    def is_open(self):
        return self.opened

    def read(self):
        return (True, self.frames.pop(0)) if self.frames else (False, None)

    def close(self):
        self.closed = True


class FakeMicrophone:
    sample_rate = 8000

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeHardware:
    def __init__(self, camera=None, microphone=None, *, microphone_error=None):
        self.camera = camera or FakeCamera()
        self.microphone = microphone or FakeMicrophone()
        self.microphone_error = microphone_error
        self.opened_camera_index = None
        self.microphone_args = None

    def open_camera(self, index):
        self.opened_camera_index = index
        return self.camera

    def open_microphone(self, index, sample_rate, block_seconds, on_samples):
        self.microphone_args = (index, sample_rate, block_seconds)
        if self.microphone_error:
            raise self.microphone_error
        on_samples([0.25])
        return self.microphone

    def list_devices(self):
        return {"cameras": [7], "microphones": [], "default_microphone": None, "errors": []}


class FakeVisualPerceptor:
    status = []

    def observe(self, frame, frame_index):
        return VisualObservation(person_count=frame_index + 1)


class FakeAudioPerceptor:
    status = []

    def __init__(self):
        self.calls = []

    def observe(self, samples, sample_rate):
        self.calls.append((samples, sample_rate))
        return AudioObservation(energy=float(samples[0]))


class SensorSourceTests(unittest.TestCase):
    def test_backend_is_injected_without_changing_observation_contract(self):
        camera = FakeCamera(["frame-1", "frame-2"])
        microphone = FakeMicrophone()
        hardware = FakeHardware(camera, microphone)
        audio = FakeAudioPerceptor()
        sleeps = []
        now = datetime(2026, 8, 14, 12, 0, 0)
        source = SensorSource(
            SETTINGS,
            hardware=hardware,
            visual=FakeVisualPerceptor(),
            audio=audio,
            clock=lambda: now,
            sleep=sleeps.append,
        )

        output = list(source.stream())

        self.assertEqual([frame for _, frame in output], ["frame-1", "frame-2"])
        self.assertEqual([item.visual.person_count for item, _ in output], [1, 2])
        self.assertEqual([item.audio.energy for item, _ in output], [0.25, 0.25])
        self.assertTrue(all(item.source == "live" for item, _ in output))
        self.assertEqual(hardware.opened_camera_index, SETTINGS["camera_index"])
        self.assertEqual(hardware.microphone_args, (2, 16000, 0.5))
        self.assertEqual(audio.calls, [([0.25], 8000)])
        self.assertEqual(sleeps, [0.125, 0.125])
        self.assertTrue(camera.closed)
        self.assertTrue(microphone.closed)

    def test_camera_is_closed_when_microphone_open_fails(self):
        camera = FakeCamera(["frame"])
        hardware = FakeHardware(camera, microphone_error=OSError("missing"))
        source = SensorSource(
            SETTINGS,
            hardware=hardware,
            visual=FakeVisualPerceptor(),
            audio=FakeAudioPerceptor(),
        )

        with self.assertRaisesRegex(RuntimeError, "마이크 장치를 열 수 없습니다"):
            list(source.stream())
        self.assertTrue(camera.closed)

    def test_device_listing_accepts_platform_backend(self):
        hardware = FakeHardware()
        self.assertEqual(list_devices(hardware)["cameras"], [7])


if __name__ == "__main__":
    unittest.main()
