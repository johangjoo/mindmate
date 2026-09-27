"""아바타 경계와 새 PC 설정을 실제 장치 없이 검증한다."""

import asyncio
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))

from app.avatar.runtime import AvatarApp
from app.avatar.vision import FaceEstimator, TargetTracker
from app.config import load_settings
from app.hardware import SoundDeviceMicrophone


class FaceBoundaryTests(unittest.TestCase):
    def test_empty_face_region_returns_unusable_sample(self):
        import numpy as np

        for x, y in ((1.1, .4), (.5, .5)):
            with self.subTest(x=x, y=y):
                estimator = FaceEstimator.__new__(FaceEstimator)
                estimator.mp = SimpleNamespace(Image=lambda **kwargs: kwargs,
                                               ImageFormat=SimpleNamespace(SRGB="SRGB"))
                estimator.settings = json.loads((ROOT / "config/avatar.json").read_text(encoding="utf-8"))
                estimator.tracker = TargetTracker()
                points = [SimpleNamespace(x=x, y=y) for _ in range(478)]
                result = SimpleNamespace(face_landmarks=[points])
                estimator.landmarker = SimpleNamespace(detect_for_video=lambda *args: result)
                sample = estimator.observe(np.zeros((480, 640, 3), dtype=np.uint8), 1.0)
                self.assertFalse(sample.valid)
                self.assertEqual(sample.quality, "invalid_face_region")


class AvatarShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def run_with_window_error(self, *, primary_error=None, runner_error=None, log_error=None):
        app = AvatarApp.__new__(AvatarApp)
        app.root = ROOT
        app.base = json.loads((ROOT / "config/avatar.json").read_text(encoding="utf-8"))
        app.token, app.clients, app.exit_requested = "test", {}, False
        app.workers = SimpleNamespace(stop=threading.Event(), start=Mock(), close=Mock(), threads=[])
        app.log = Mock()
        if log_error:
            app.log.write.side_effect = lambda kind, **kwargs: (_ for _ in ()).throw(log_error) if kind == "shutdown" else None
        runner = SimpleNamespace(setup=AsyncMock(), cleanup=AsyncMock(side_effect=runner_error))
        site = SimpleNamespace(start=AsyncMock(), _server=SimpleNamespace(
            sockets=[SimpleNamespace(getsockname=lambda: ("127.0.0.1", 12345))]))
        window = SimpleNamespace(is_open=Mock(return_value=False, side_effect=primary_error),
                                 close=Mock(side_effect=subprocess.TimeoutExpired("browser", 10)))
        with patch("aiohttp.web.AppRunner", return_value=runner), \
             patch("aiohttp.web.TCPSite", return_value=site), \
             patch("app.avatar.runtime.AvatarWindow", return_value=window), \
             patch.object(Path, "read_bytes", return_value=b"model"):
            try:
                await app.serve()
            except Exception as error:
                caught = error
            else:
                self.fail("Expected shutdown error")
        self.assertTrue(app.workers.stop.is_set())
        runner.cleanup.assert_awaited_once()
        app.workers.close.assert_called_once()
        app.log.close.assert_called_once()
        return caught

    async def test_browser_timeout_still_releases_all_resources(self):
        self.assertIsInstance(await self.run_with_window_error(), RuntimeError)

    async def test_cleanup_failure_preserves_original_runtime_error(self):
        primary = ValueError("original runtime failure")
        self.assertIs(await self.run_with_window_error(primary_error=primary), primary)

    async def test_server_cleanup_failure_still_closes_workers_and_log(self):
        await self.run_with_window_error(runner_error=OSError("server cleanup failed"))

    async def test_shutdown_log_write_failure_still_closes_log(self):
        await self.run_with_window_error(log_error=OSError("log write failed"))


class PortableMicrophoneTests(unittest.TestCase):
    def test_default_configuration_uses_system_microphone(self):
        self.assertIsNone(load_settings(ROOT).raw["microphone_index"])

    def test_null_device_uses_sounddevice_default_with_sample_rate_fallback(self):
        stream = Mock()
        sd = SimpleNamespace(check_input_settings=Mock(side_effect=ValueError("unsupported rate")),
                             query_devices=Mock(return_value={"default_samplerate": 48000}),
                             InputStream=Mock(return_value=stream))
        with patch.dict(sys.modules, {"sounddevice": sd}):
            microphone = SoundDeviceMicrophone(None, 16000, .5, lambda _: None)
            self.assertEqual(microphone.sample_rate, 48000)
            self.assertIsNone(sd.InputStream.call_args.kwargs["device"])
            microphone.close()
