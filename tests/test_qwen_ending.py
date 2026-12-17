"""Opt-in Qwen ending tests. All audio is generated in memory."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from console_session import _speech_pcm


RATE = 24_000
PITCH = 170


def tone(milliseconds=1400):
    t = np.arange(RATE * milliseconds // 1000) / RATE
    return np.rint(10_000 * np.sin(2 * np.pi * PITCH * t)).astype("<i2").tobytes()


class Voice:
    expected_sample_rate = RATE

    def __init__(self, blocks, model="qwen-1.7b", error=None):
        self.tts_model = model
        self.blocks = blocks
        self.error = error

    async def stream_pcm(self, text, *, character_id):
        for block in self.blocks:
            yield block
        if self.error:
            raise self.error


async def render(voice, **options):
    return b"".join([block async for block in _speech_pcm(voice, "test", "study", **options)])


class EndingTests(unittest.IsolatedAsyncioTestCase):
    async def test_voiced_release_preserves_attack_pitch_and_final_zero(self):
        original = tone()
        data = await render(Voice([original]), ease_ending=True)
        self.assertGreater(len(data), len(original))
        self.assertLessEqual(len(data) - len(original), 2 * RATE // 10)
        attack = 2 * RATE * 400 // 1000
        self.assertEqual(data[:attack], original[:attack])
        samples = np.frombuffer(data, dtype="<i2").astype(float)
        self.assertEqual(samples[-1], 0)
        # Appending zeroes only would lengthen the stream but not the voice.
        self.assertGreater(np.max(np.abs(samples[len(original) // 2:])), 100)
        ending = samples[-RATE // 10:]
        crossings = np.flatnonzero((ending[:-1] <= 0) & (ending[1:] > 0))
        self.assertGreaterEqual(len(crossings), 12)
        self.assertAlmostEqual(RATE / np.mean(np.diff(crossings)), PITCH, delta=5)
        # A discontinuity at a splice is much larger than a normal sample step.
        self.assertLess(np.max(np.abs(np.diff(samples))), 1500)

    async def test_opt_in_does_not_change_other_models_or_default_output(self):
        pcm = tone()
        normal = await render(Voice([pcm]))
        self.assertEqual(len(normal), len(pcm))
        self.assertEqual(normal, await render(Voice([pcm]), ease_ending=False))
        for model in ("qwen-0.6b", "cosyvoice"):
            with self.subTest(model=model):
                voice = Voice([pcm], model=model)
                self.assertEqual(await render(voice, ease_ending=True), await render(voice))

    async def test_low_playback_buffer_never_starves_the_speaker_for_an_edit(self):
        pcm = tone()
        voice = Voice([pcm[i:i+8192] for i in range(0, len(pcm), 8192)])
        normal = await render(voice)
        slow = await render(voice, ease_ending=True, buffered=lambda: 0.0)
        fast = await render(voice, ease_ending=True, buffered=lambda: 1.0)
        self.assertEqual(slow, normal)
        self.assertGreater(len(fast), len(normal))

    async def test_vowel_extension_keeps_the_final_unvoiced_sound_and_short_pause(self):
        fricative = np.random.default_rng(4).integers(-4000, 4001, size=RATE // 20, dtype="<i2")
        suffix = fricative.tobytes() + bytes(2 * RATE // 20)
        pcm = tone() + suffix
        output = await render(Voice([pcm]), ease_ending=True)
        self.assertGreater(len(output), len(pcm))
        self.assertTrue(output.endswith(suffix))

    async def test_no_extension_of_silence_noise_short_or_already_quiet_endings(self):
        noise = np.random.default_rng(152).integers(-9000, 9001, size=RATE * 14 // 10, dtype="<i2")
        for case, pcm in (
            ("empty", b""), ("silence", bytes(len(tone()))), ("noise", noise.tobytes()),
            ("short", tone(200)), ("500ms silence", tone() + bytes(RATE)),
            ("750ms silence", tone() + bytes(3 * RATE // 2)),
        ):
            with self.subTest(case=case):
                data = await render(Voice([pcm]), ease_ending=True)
                self.assertEqual(len(data), len(pcm))
                if data:
                    self.assertEqual(data[-2:], b"\0\0")

    async def test_odd_http_boundaries_and_short_final_reads_match_single_block(self):
        pcm = tone()
        complete = await render(Voice([pcm]), ease_ending=True)
        for last_size in (1, 2, 11, 128):
            with self.subTest(last_size=last_size):
                cuts = [0, 1, 511, *range(8191, len(pcm) - last_size, 8192), len(pcm) - last_size, len(pcm)]
                voice = Voice([pcm[a:b] for a, b in zip(cuts, cuts[1:])])
                blocks = [b async for b in _speech_pcm(voice, "test", "study", ease_ending=True)]
                self.assertTrue(all(len(block) % 2 == 0 for block in blocks))
                self.assertEqual(b"".join(blocks), complete)

    async def test_odd_total_pcm_is_not_treated_as_a_complete_utterance(self):
        with self.assertRaises(ValueError):
            await render(Voice([tone(), b"\x01"]), ease_ending=True)

    async def test_optional_edit_failure_and_malformed_eof_keep_all_real_samples(self):
        pcm = tone()
        with patch("audio.voice_ending.ease_voiced_ending", side_effect=ValueError("failed")):
            self.assertEqual(await render(Voice([pcm]), ease_ending=True), await render(Voice([pcm])))
        received = bytearray()
        with self.assertRaises(ValueError):
            async for block in _speech_pcm(Voice([pcm+b'x']), "test", "study", ease_ending=True):
                received.extend(block)
        self.assertEqual(received, pcm)

    async def test_transport_failure_does_not_fabricate_a_successful_ending(self):
        pcm = tone()
        voice = Voice([pcm[:8192], pcm[8192:]], error=ConnectionError("synthetic disconnect"))
        received = bytearray()
        with self.assertRaises(ConnectionError):
            async for block in _speech_pcm(voice, "test", "study", ease_ending=True):
                received.extend(block)
        self.assertEqual(received, pcm)

    async def test_stalled_read_releases_reserved_audio_before_eof(self):
        gate = asyncio.Event()
        pcm = tone()

        class Stalled(Voice):
            async def stream_pcm(self, text, *, character_id):
                yield pcm
                await gate.wait()

        stream = _speech_pcm(Stalled([]), "test", "study", ease_ending=True, buffered=lambda: .17)
        first = await anext(stream)
        self.assertLess(len(first), len(pcm) - 576)
        more = await asyncio.wait_for(anext(stream), .5)
        self.assertEqual(first + more, pcm[:-576])
        gate.set()
        self.assertEqual(len(await anext(stream)), 576)
        await stream.aclose()

    async def test_interruption_cancels_the_read_without_replaying_the_tail(self):
        waiting = asyncio.Event()
        stopped = asyncio.Event()

        class Stalled(Voice):
            async def stream_pcm(self, text, *, character_id):
                try:
                    yield tone()
                    waiting.set()
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

        stream = _speech_pcm(Stalled([]), "test", "study", ease_ending=True, buffered=lambda: 1.)
        await anext(stream)
        read = asyncio.create_task(anext(stream))
        await asyncio.wait_for(waiting.wait(), .5)
        read.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await read
        self.assertTrue(stopped.is_set())


if __name__ == "__main__":
    unittest.main()
