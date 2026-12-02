import io
import struct
import unittest

from gesture.camera_pipe import read_frame


class CameraPipeTests(unittest.TestCase):
    def test_rgb_and_capture_time_preserved(self):
        payload = bytes([11, 22, 33]) * (640 * 480)
        frame, at = read_frame(io.BytesIO(struct.pack('!dI', 42.5, len(payload)) + payload))
        self.assertEqual(at, 42.5)
        self.assertEqual(frame.shape, (480, 640, 3))
        self.assertEqual(frame[100, 200].tolist(), [11, 22, 33])

    def test_truncated_pipe_reports_error(self):
        for data in (b'', b'123', struct.pack('!dI', 1, 921600) + b'123'):
            with self.assertRaises(RuntimeError):
                read_frame(io.BytesIO(data))

    def test_bad_header_rejected_before_allocation(self):
        for at, size in ((1, 2**32-1), (float('nan'), 921600)):
            with self.assertRaises(RuntimeError):
                read_frame(io.BytesIO(struct.pack('!dI', at, size)))
