"""System-Python CSI capture for hosts with a different inference Python.

Bounded local pipe only; no recording or network transmission.
"""
import argparse
import signal
import struct
import sys
import time


def main():
    def stop_capture(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop_capture)
    from picamera2 import Picamera2
    parser = argparse.ArgumentParser()
    parser.add_argument('--index', type=int, default=0)
    args = parser.parse_args()
    camera = Picamera2(args.index)
    try:
        camera.configure(camera.create_video_configuration(
            main={'size': (640, 480), 'format': 'BGR888'}, buffer_count=2,
            controls={'FrameRate': 10}))
        camera.start()
        while True:
            frame = camera.capture_array('main')
            captured_at = time.monotonic()
            data = frame.tobytes()
            sys.stdout.buffer.write(struct.pack('!dI', captured_at, len(data)))
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        camera.close()


if __name__ == '__main__':
    main()
