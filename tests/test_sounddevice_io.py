"""Synthetic PCM and PortAudio clocks only. No audio devices are opened."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from audio import sounddevice_io as audio


class AudioIOTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = SimpleNamespace(time=Mock(return_value=1000.0), monotonic=Mock(return_value=10.0))
        self.enterContext(patch.object(audio, "time", self.clock))
        self.settings = self.enterContext(patch.object(audio, "choose_stream_settings",
                                                       return_value=(24000, "mock")))
        self.mic = self.enterContext(patch.object(audio.sd, "RawInputStream"))
        self.out = self.enterContext(patch.object(audio.sd, "RawOutputStream"))
        self.mic.return_value.latency = 0.08
        self.out.return_value.latency = 0.11

    def make_audio(self, chunk_ms=40):
        device = audio.SoundDeviceAudioIO(chunk_ms=chunk_ms)
        self.addAsyncCleanup(device.stop)
        return device

    def feed(self, sample, adc=0.0):
        info = SimpleNamespace(inputBufferAdcTime=adc, currentTime=30.0)
        self.mic.call_args.kwargs["callback"](bytes((sample, 0)) * 960, 960, info, False)

    def render(self, dac=30.08):
        info = SimpleNamespace(outputBufferDacTime=dac, currentTime=30.0)
        frames = self.out.call_args.kwargs["blocksize"]
        pcm = bytearray(2 * frames)
        self.out.call_args.kwargs["callback"](pcm, frames, info, False)
        return pcm

    async def test_start_input_preserves_first_chunk_and_reports_capture_end(self):
        device = self.make_audio()
        await device.start_input()
        self.feed(7, adc=29.90)
        self.out.return_value.start.assert_not_called()
        await device.start()
        await device.start()
        self.mic.return_value.start.assert_called_once()
        self.out.return_value.start.assert_called_once()
        chunk = await asyncio.wait_for(device.read_input_chunk(), 1)
        self.assertEqual(chunk.pcm16, b"\x07\x00" * 960)
        self.assertAlmostEqual(chunk.captured_at, 999.94)  # 100 ms ADC lag minus 40 ms of speech

    async def test_overflow_keeps_latest_six_seconds_and_late_arrivals_expire(self):
        device = self.make_audio()
        await device.start_input()
        for index in range(153):
            self.feed(index)
        await asyncio.sleep(0)
        self.assertEqual(device._input_queue.qsize(), 150)
        first = await asyncio.wait_for(device.read_input_chunk(), 1)
        self.assertEqual(first.pcm16[0], 3)
        self.assertAlmostEqual(first.captured_at, 999.96)
        self.clock.time.return_value += 7
        self.feed(220)
        latest = await asyncio.wait_for(device.read_input_chunk(), 1)
        self.assertEqual(latest.pcm16[0], 220)
        self.assertTrue(device._input_queue.empty())

    async def test_stop_discards_queued_and_scheduled_capture(self):
        device = self.make_audio()
        await device.start_input()
        self.feed(2)
        await asyncio.sleep(0)
        self.feed(3)
        await device.stop()
        await asyncio.sleep(0)
        await device.stop()
        self.assertTrue(device._input_queue.empty())
        self.mic.return_value.stop.assert_called_once()
        self.out.return_value.stop.assert_not_called()
        self.out.return_value.close.assert_called_once()
        self.mic.return_value.close.assert_called_once()

    async def test_output_open_failure_closes_input(self):
        self.out.side_effect = RuntimeError("unavailable")
        with self.assertRaises(RuntimeError):
            self.make_audio()
        self.mic.return_value.close.assert_called_once()

    async def test_input_start_failure_closes_both_streams_without_starting_output(self):
        device = self.make_audio()
        self.mic.return_value.start.side_effect = RuntimeError("cannot start")
        with self.assertRaises(RuntimeError):
            await device.start_input()
        self.mic.return_value.close.assert_called_once()
        self.out.return_value.start.assert_not_called()
        self.out.return_value.close.assert_called_once()

    async def test_output_start_failure_discards_input_and_closes_both_streams(self):
        device = self.make_audio()
        await device.start_input()
        self.feed(42)
        await asyncio.sleep(0)
        self.out.return_value.start.side_effect = RuntimeError("cannot start")
        with self.assertRaises(RuntimeError):
            await device.start()
        self.assertTrue(device._input_queue.empty())
        self.mic.return_value.stop.assert_called_once()
        self.mic.return_value.close.assert_called_once()
        self.out.return_value.close.assert_called_once()

    async def test_remaining_includes_device_latency_and_excludes_zero_padding(self):
        device = self.make_audio()
        await device.start()
        pcm = b"\x11\x00" * 1200  # 50 ms split across two 40 ms callbacks
        self.assertAlmostEqual(device.queue_output_audio(pcm), 0.05)
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0.16)  # stream estimate
        self.assertEqual(self.render(), pcm[:1920])
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0.13)  # actual DAC timestamp
        self.clock.monotonic.return_value = 10.04
        self.assertEqual(self.render(), pcm[1920:] + bytes(1440))
        self.assertEqual(device.get_played_output_duration_ms(), 0)
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0.09)
        self.clock.monotonic.return_value = 10.1055
        self.assertEqual(device.get_played_output_duration_ms(), 25)
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0.0245)
        self.assertEqual(self.render(), bytes(1920))
        self.clock.monotonic.return_value = 10.131
        self.assertEqual(device.get_buffered_output_duration(), 0)
        self.assertEqual(device.get_played_output_duration_ms(), 50)

    async def test_resampled_output_uses_stream_rate_and_falls_back_to_device_latency(self):
        self.settings.side_effect = [(24000, "input"), (48000, "output")]
        device = self.make_audio()
        await device.start()
        queued = device.queue_output_audio(b"\x33\x00" * 480)
        self.render(dac=0)
        self.assertEqual(device.output_counts(), {
            "queued": 959, "sent": 959, "discarded": 0, "underflows": 0, "rate": 48000,
        })
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0.11 + queued)
        self.clock.monotonic.return_value = 10.14
        self.assertEqual(device.get_played_output_duration_ms(), int(1000 * queued))

    async def test_output_counts_survive_tracking_reset_interrupt_and_stop(self):
        device = audio.SoundDeviceAudioIO(channels=2)
        self.addAsyncCleanup(device.stop)
        await device.start()
        output = self.out.call_args.kwargs["callback"]
        self.assertEqual(device.output_counts(), {
            "queued": 0, "sent": 0, "discarded": 0, "underflows": 0, "rate": 24000,
        })
        device.queue_output_audio(bytes(4 * 3000))
        output(bytearray(4 * 2400), 2400, None, SimpleNamespace(output_underflow=True))
        device.reset_output_tracking()
        device.clear_output_audio()
        device.clear_output_audio()
        self.assertEqual(device.output_counts(), {
            "queued": 3000, "sent": 2400, "discarded": 600, "underflows": 1, "rate": 24000,
        })
        device.queue_output_audio(bytes(4 * 100))
        output(bytearray(4 * 2400), 2400, None, SimpleNamespace(output_underflow=False))
        output(bytearray(4 * 2400), 2400, None, SimpleNamespace(output_underflow=True))
        device.queue_output_audio(bytes(4 * 200))
        await device.stop()
        await device.stop()
        self.assertEqual(device.output_counts(), {
            "queued": 3300, "sent": 2500, "discarded": 800, "underflows": 2, "rate": 24000,
        })

    async def test_idle_silence_before_new_audio_and_invalid_timestamp(self):
        device = self.make_audio(chunk_ms=100)
        await device.start()
        self.render(dac=float("nan"))
        self.assertEqual(device.get_buffered_output_duration(), 0)
        self.clock.monotonic.return_value += 0.06
        device.queue_output_audio(bytes(4800))
        # Next callback in 40 ms, 110 ms device latency and 100 ms of audio.
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0.25)
        self.clock.monotonic.return_value += 0.04
        self.render(dac=0)
        self.clock.monotonic.return_value += 0.11 + 0.1
        self.assertAlmostEqual(device.get_buffered_output_duration(), 0)
        self.assertEqual(device.get_played_output_duration_ms(), 100)

    async def test_interrupt_drops_pending_without_crediting_the_rest(self):
        device = self.make_audio()
        await device.start()
        device.queue_output_audio(b"\x33\x00" * 2000)
        self.render()
        self.clock.monotonic.return_value = 10.09
        device.clear_output_audio()
        self.assertEqual(device.get_buffered_output_duration(), 0)
        self.assertEqual(self.render(), bytes(1920))
        self.clock.monotonic.return_value = 11
        self.assertEqual(device.get_played_output_duration_ms(), 10)
        device.reset_output_tracking()
        self.assertEqual(device.get_played_output_duration_ms(), 0)

    async def test_new_item_does_not_inherit_audio_from_previous_item(self):
        device = self.make_audio()
        await device.start()
        device.queue_output_audio(bytes(2400))
        self.render()
        device.reset_output_tracking()
        device.queue_output_audio(bytes(480))
        self.clock.monotonic.return_value = 10.04
        self.render()
        self.clock.monotonic.return_value = 10.125
        self.assertEqual(device.get_played_output_duration_ms(), 0)
        self.clock.monotonic.return_value = 10.15
        self.assertEqual(device.get_played_output_duration_ms(), 10)


if __name__ == "__main__":
    unittest.main()
