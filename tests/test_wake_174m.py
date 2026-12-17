"""Synthetic Sherpa model selection and short-call endpoint regressions."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wakeword.sherpa_detector import CHUNK_SIZE, SherpaWakeWordDetector


MODEL = "icefall-asr-ko-streaming-zipformer-174m"
PHRASES = ("별빛아", "별비차", "별빛")


class Wake174MTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rec = Mock()
        self.rec.create_stream.side_effect = lambda **kwargs: Mock()
        self.rec.is_ready.return_value = False
        self.rec.get_result.return_value = ""
        self.rec.is_endpoint.return_value = True
        self.audio = self.enterContext(patch("wakeword.sherpa_detector.sd.InputStream", return_value=nullcontext()))
        self.enterContext(patch("builtins.print"))
        self.rows = []

    def test_chunk16_int8_model_builds_hotwords_from_tokens_alone(self):
        def build(**options):
            vocabulary = Path(options["bpe_vocab"]).read_text(encoding="utf-8")
            self.assertEqual([line.split()[0] for line in vocabulary.splitlines()], ["▁별", "빛", "아"])
            return self.rec

        create = Mock(side_effect=build)
        sherpa = SimpleNamespace(OnlineRecognizer=SimpleNamespace(from_transducer=create))
        with TemporaryDirectory() as root, patch.dict(sys.modules, sherpa_onnx=sherpa):
            directory = Path(root) / MODEL
            directory.mkdir()
            files = {key: directory / f"{key}-epoch-99-avg-1-chunk-16-left-128.int8.onnx"
                     for key in ("encoder", "decoder", "joiner")}
            for path in files.values():
                path.touch()
            files["tokens"] = directory / "tokens.txt"
            files["tokens"].write_text("<blk> 0\n<sos/eos> 1\n<unk> 2\n▁별 3\n빛 4\n아 5\n", encoding="utf-8")
            detector = SherpaWakeWordDetector(PHRASES, directory, prefer_name=True)
            detector._new_stream(PHRASES)
            self.rec.create_stream.assert_called_once_with(hotwords="별빛아")
            detector._new_stream(("하늘아",))
            self.rec.create_stream.assert_called_with(hotwords="하늘아")
            create.assert_called_once()
            options = create.call_args.kwargs
            for key, path in files.items():
                self.assertEqual(Path(options[key]), path)
            self.assertEqual(options["modeling_unit"], "bpe")
            self.assertEqual(options["num_threads"], 1)
            self.assertEqual(options["decoding_method"], "modified_beam_search")

    async def start(self, *, name=MODEL, prefer=True, monitor=True):
        with patch.object(SherpaWakeWordDetector, "_build_recognizer", return_value=self.rec), \
                patch.object(SherpaWakeWordDetector, "_resolve_model_dir", return_value=Path(name)):
            self.detector = SherpaWakeWordDetector(PHRASES, Path(name), prefer_name=prefer, debounce_seconds=0)
        if monitor:
            self.detector.set_monitor(lambda *row: self.rows.append(row))
        self.task = asyncio.create_task(self.detector.wait_for_wake_phrase())
        await asyncio.sleep(0)
        self.mic = self.audio.call_args.kwargs["callback"]

    async def asyncTearDown(self):
        if hasattr(self, "task") and not self.task.done():
            self.task.cancel()
            self.detector._queue.put_nowait(None)
            await asyncio.gather(self.task, return_exceptions=True)

    async def feed(self, *levels):
        stop = self.rec.get_result.call_count + len(levels)
        for level in levels:
            self.mic(np.full((CHUNK_SIZE, 1), level, np.float32), CHUNK_SIZE, None, None)
        for _ in range(1000):
            if self.task.done():
                await self.task
            if self.rec.get_result.call_count >= stop:
                return
            await asyncio.sleep(.001)
        self.fail("Recognizer did not process the synthetic blocks")

    async def test_only_recent_activity_holds_empty_endpoint_for_five_blocks(self):
        await self.start()
        # Bracket the cutoff without rounding to whole dB or relying on float32 ties.
        await self.feed(10 ** (-45.1 / 20), 10 ** (-44.9 / 20), 0, 0, 0, 0, 0)
        self.assertEqual([row[3] for row in self.rows], [True, False, False, False, False, False, True])
        self.assertEqual(self.rec.create_stream.call_count, 3)

    async def test_continuous_sound_cannot_defer_beyond_75_blocks(self):
        await self.start()
        await self.feed(*([.1] * 75), 0)
        self.assertEqual([row[3] for row in self.rows], [False] * 74 + [True, True])

    async def test_nonempty_text_and_endpoint_only_name_still_reset(self):
        await self.start()
        self.rec.get_result.side_effect = ["", "오늘", "", "별빛", "별빛아", ""]
        self.rec.is_endpoint.side_effect = [False, True, True, True, False, True]
        await self.feed(.1, .1, 0, .1, .1, 0)
        self.assertEqual([row[2:4] for row in self.rows],
                         [(None, False), (None, True), (None, True),
                          ("별빛", True), ("별빛아", False), (None, True)])
        self.assertEqual(self.rec.create_stream.call_count, 6)

    async def test_normal_mode_keeps_the_call_until_a_late_match(self):
        await self.start(monitor=False)
        self.rec.get_result.side_effect = ["", "", "별비차"]
        self.rec.is_endpoint.side_effect = [False, True, False]
        await self.feed(.1, 0, 0)
        self.assertEqual(await asyncio.wait_for(self.task, 1), "별비차")
        self.rec.create_stream.assert_called_once()
        self.audio.assert_called_once()

    async def test_name_change_and_monitor_switch_clear_activity(self):
        await self.start()
        await self.feed(.1)
        self.detector.set_wake_phrases(("하늘아",))
        await self.feed(0, .1)
        self.detector.set_monitor(lambda *row: self.rows.append(row))
        await self.feed(0)
        self.assertEqual([row[3] for row in self.rows], [False, True, False, True])

    async def test_similarly_named_model_keeps_original_endpoint_handling(self):
        await self.start(name=MODEL + "-old")
        await self.feed(.1)
        self.assertTrue(self.rows[0][3])

    async def test_unfocused_detector_keeps_original_endpoint_handling(self):
        await self.start(prefer=False)
        await self.feed(.1)
        self.assertTrue(self.rows[0][3])
