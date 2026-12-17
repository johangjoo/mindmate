"""Live wake diagnostics, with synthetic microphone blocks and ASR results."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from pathlib import Path
import queue
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wakeword.sherpa_detector import CHUNK_SIZE, SherpaWakeWordDetector


async def until(predicate):
    for _ in range(1000):
        if predicate():
            return
        await asyncio.sleep(.001)
    raise AssertionError("Detector timed out")


class WakeMonitorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rec = Mock()
        self.rec.create_stream.side_effect = lambda: Mock()
        self.rec.is_ready.return_value = False
        self.rec.is_endpoint.return_value = False
        self.audio = self.enterContext(patch("wakeword.sherpa_detector.sd.InputStream", return_value=nullcontext()))
        self.output = self.enterContext(patch("builtins.print"))
        self.wake = Mock()
        with patch.object(SherpaWakeWordDetector, "_build_recognizer", return_value=self.rec), \
                patch.object(SherpaWakeWordDetector, "_resolve_model_dir"):
            self.detector = SherpaWakeWordDetector(("별빛아", "별빛"), None, debounce_seconds=0,
                                                   prefer_name=True, on_recognition=self.wake)

    async def start(self):
        self.task = asyncio.create_task(self.detector.wait_for_wake_phrase())
        await until(lambda: self.audio.called)
        self.mic = self.audio.call_args.kwargs["callback"]

    def feed(self, value=0., overflow=False):
        self.mic(np.full((CHUNK_SIZE, 1), value, np.float32), CHUNK_SIZE, None,
                 SimpleNamespace(input_overflow=overflow))

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def test_pi_ambient_text_is_not_logged(self):
        self.rec.get_result.side_effect = ["기록 금지", "별빛아"]
        with patch.dict("os.environ", {"MINDMATE_PROFILE": "pi"}):
            await self.start()
            self.feed()
            self.feed()
            self.assertEqual(await asyncio.wait_for(self.task, 1), "별빛아")
        self.wake.assert_called_once_with("detect", "별빛아")
        self.output.assert_not_called()

    async def test_each_block_uses_real_matching_and_rearms_without_reopening(self):
        self.rec.get_result.side_effect = ["", " 별빛 ", " 별빛 ", "별빛아", "별빛아"]
        self.rec.is_endpoint.side_effect = [False, False, True, False, False]
        rows = []
        loop = asyncio.get_running_loop()

        def monitor(*row):
            self.assertIs(asyncio.get_running_loop(), loop)
            rows.append(row)

        self.detector.set_monitor(monitor)
        await self.start()
        self.feed()
        with patch.object(self.detector._queue, "put_nowait", side_effect=queue.Full):
            self.feed(overflow=True)
        self.feed(.5, overflow=True)
        self.feed(.1)
        self.feed(1.)
        self.feed(.01)
        await until(lambda: len(rows) == 5)
        self.assertEqual(rows, [
            (-96, "", None, False, 0),
            (-6, " 별빛 ", None, False, 3),
            (-20, " 별빛 ", "별빛", True, 0),
            (0, "별빛아", "별빛아", False, 0),
            (-40, "별빛아", "별빛아", False, 0),
        ])
        self.assertEqual(self.rec.create_stream.call_count, 4)
        self.assertFalse(self.task.done())
        self.wake.assert_not_called()
        self.audio.assert_called_once()
        self.output.assert_not_called()

    async def test_attach_and_detach_discard_pending_and_queued_matches(self):
        self.detector._debounce = .03
        self.rec.get_result.return_value = "별빛아"
        monitor = Mock()
        await self.start()
        self.feed()
        await until(lambda: self.rec.get_result.called)
        self.feed()
        self.detector.set_monitor(monitor)
        self.feed()
        await until(lambda: self.rec.get_result.call_count == 2)
        self.wake.assert_not_called()
        self.feed()
        self.detector.set_monitor(None)
        await until(lambda: self.rec.create_stream.call_count == 3)
        self.wake.assert_not_called()
        monitor.assert_not_called()
        self.feed()
        self.assertEqual(await asyncio.wait_for(self.task, 1), "별빛아")
        self.assertEqual(self.rec.get_result.call_count, 3)
        self.wake.assert_called_once_with("detect", "별빛아")
        self.audio.assert_called_once()
