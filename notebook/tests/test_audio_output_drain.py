"""PortAudio scheduled-block accounting without constructing audio devices."""
from collections import deque
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from audio.sounddevice_io import SoundDeviceAudioIO


class OutputDrainTests(unittest.TestCase):
    def audio(self, pcm=b'\x01\x00'*4):
        audio = SoundDeviceAudioIO.__new__(SoundDeviceAudioIO)
        audio._playback_lock = threading.Lock()
        audio._playback_buffer = bytearray(pcm)
        audio._playback_spans = deque([(len(pcm), None)]) if pcm else deque()
        audio._played_output_bytes = 0
        audio._playback_callback = None
        audio._loop = None
        audio._output_sample_rate = 1000
        audio._output_drain_until = 0
        return audio

    def test_last_nonzero_device_block_includes_scheduled_delay_and_duration(self):
        audio = self.audio(); output = bytearray(8)
        with patch('audio.sounddevice_io.time.monotonic', return_value=100):
            audio._on_output(output, 4, SimpleNamespace(currentTime=10, outputBufferDacTime=10.02), None)
            self.assertEqual(output, b'\x01\x00'*4)
            self.assertEqual(len(audio._playback_buffer), 0)
            self.assertAlmostEqual(audio.get_output_drain_remaining(), .024)

    def test_queue_clear_does_not_retract_already_handed_device_block(self):
        audio = self.audio()
        with patch('audio.sounddevice_io.time.monotonic', return_value=100):
            audio._on_output(bytearray(8), 4, SimpleNamespace(currentTime=10, outputBufferDacTime=10), None)
            audio.clear_output_audio()
            self.assertAlmostEqual(audio.get_output_drain_remaining(), .004)
        with patch('audio.sounddevice_io.time.monotonic', return_value=101):
            self.assertEqual(audio.get_output_drain_remaining(), 0)

    def test_silent_callbacks_do_not_extend_pending_deadline(self):
        audio = self.audio(b'\0'*8)
        audio._output_drain_until = 100.01
        with patch('audio.sounddevice_io.time.monotonic', return_value=100):
            audio._on_output(bytearray(8), 4, SimpleNamespace(currentTime=10, outputBufferDacTime=20), None)
            self.assertAlmostEqual(audio.get_output_drain_remaining(), .01)

    def test_invalid_or_missing_portaudio_clock_uses_one_block_duration(self):
        for timing in (None, SimpleNamespace(currentTime=0, outputBufferDacTime=float('nan')),
                       SimpleNamespace(currentTime=10, outputBufferDacTime=9)):
            audio = self.audio()
            with self.subTest(timing=timing), patch('audio.sounddevice_io.time.monotonic', return_value=100):
                audio._on_output(bytearray(8), 4, timing, None)
                self.assertAlmostEqual(audio.get_output_drain_remaining(), .004)


if __name__ == '__main__':
    unittest.main()
