"""Read fixed-size RGB frames from the system Picamera2 process."""
import math
from pathlib import Path
import struct
import subprocess

import numpy as np


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise RuntimeError('CSI camera pipe closed')
        data.extend(chunk)
    return data


def read_frame(stream):
    captured_at, size = struct.unpack('!dI', read_exact(stream, 12))
    if not math.isfinite(captured_at) or size != 640 * 480 * 3:
        raise RuntimeError('invalid CSI frame header')
    frame = np.frombuffer(read_exact(stream, size), dtype=np.uint8).reshape(480, 640, 3)
    return frame, captured_at


class CameraPipe:
    def __init__(self, python, index):
        self.process = subprocess.Popen(
            [python, '-u', '-m', 'gesture.picamera_capture', '--index', str(index)],
            cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def read(self):
        return read_frame(self.process.stdout)

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.process.stdout.close()
