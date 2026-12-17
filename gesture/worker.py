"""One local camera owner. JSON events only; no images or recordings on disk."""
import argparse
import base64
import json
import math
import os
import signal
import sys
import threading
import time
from pathlib import Path

from gesture.stability import StopGate


def emit(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)


def control_lines(stream):
    if os.name != 'nt':
        yield from stream
        return
    # A blocking CRT stdin read on Windows can lock NumPy/MediaPipe DLL startup.
    # Peek at the parent pipe first, then read only bytes already available.
    import ctypes
    from ctypes import wintypes
    import msvcrt
    peek = ctypes.WinDLL('kernel32', use_last_error=True).PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                     ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                     ctypes.POINTER(wintypes.DWORD)]
    peek.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(stream.fileno())
    buffer = b''
    while True:
        available = wintypes.DWORD()
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            return
        if not available.value:
            time.sleep(.02)
            continue
        buffer += os.read(stream.fileno(), min(available.value, 4096))
        while b'\n' in buffer:
            line, buffer = buffer.split(b'\n', 1)
            yield line.decode('utf-8', errors='replace')
        if len(buffer) > 4096:
            buffer = b''


class HandControl:
    """Latest-only control mailbox; camera ownership never changes with mode."""
    def __init__(self, enabled=True):
        self.state = (enabled, 0)
        self.lock = threading.Lock()

    def read(self, stream):
        for line in stream:
            try:
                message = json.loads(line)
                enabled, epoch = message['enabled'], message['mode_id']
                if message.get('type') != 'hands' or type(enabled) is not bool or type(epoch) is not int:
                    continue
                with self.lock:
                    if epoch > self.state[1]:
                        self.state = (enabled, epoch)
            except (ValueError, TypeError, KeyError):
                continue

    def snapshot(self):
        with self.lock:
            return self.state


class HandInference:
    """No MediaPipe import, model load or process_rgb call while hands are OFF."""
    def __init__(self, factory, *, studio=False):
        self.factory = factory
        self.processor = None
        self.epoch = None
        self.studio = studio
        self.landmarks = ()
        self.clipped = False
        self.hold_seconds = float(os.getenv('MINDMATE_GESTURE_HOLD_SECONDS', '1.0'))
        if not math.isfinite(self.hold_seconds) or not 0.1 <= self.hold_seconds <= 3:
            raise ValueError('MINDMATE_GESTURE_HOLD_SECONDS must be between 0.1 and 3')
        self.gate = StopGate(hold_seconds=self.hold_seconds)
        self.frames = 0

    def process(self, frame, captured_at, enabled, epoch):
        self.clipped = False
        if epoch != self.epoch:
            self.epoch = epoch
            self.gate = StopGate(hold_seconds=self.hold_seconds)
        if not enabled:
            self.close()
            return False, False, False
        if self.processor is None:
            self.processor = self.factory()
        result = self.processor.process_rgb(frame, int(captured_at * 1000))
        if self.studio:
            self.landmarks = result['landmarks']
        self.frames += 1
        fresh = 0 <= time.monotonic() - captured_at <= .5
        opened = bool(result['stop']['detected'])
        self.clipped = fresh and result['stop'].get('measurements', {}).get('clipped') is True
        stop = self.gate.update(opened if fresh else False, captured_at)
        return bool(result['landmarks']), opened, stop

    def hold_progress(self):
        # Reflect the detector's actual, gap-sensitive time base.
        gate = self.gate
        if not self.landmarks or gate.started_at is None:
            return 0.0
        if gate.latched:
            return 1.0
        return min(1.0, (gate.last_at - gate.started_at) / gate.hold_seconds)

    def close(self):
        self.landmarks = ()
        if self.processor is not None:
            self.processor.close()
            self.processor = None


def studio_jpeg(rgb, landmarks, opened):
    """Draw only on a disposable BGR copy, never on a scene-analysis frame."""
    import cv2
    image = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if len(landmarks) == 21:
        height, width = image.shape[:2]
        points = [(round(p['x'] * (width - 1)), round(p['y'] * (height - 1))) for p in landmarks]
        outline = (52, 35, 15)
        color = (180, 245, 85) if opened else (255, 201, 102)
        chains = ((0, 1, 2, 3, 4), (0, 5, 9, 13, 17, 0), (5, 6, 7, 8),
                  (9, 10, 11, 12), (13, 14, 15, 16), (17, 18, 19, 20))
        for ink, thickness in ((outline, 6), (color, 3)):
            for chain in chains:
                for a, b in zip(chain, chain[1:]):
                    cv2.line(image, points[a], points[b], ink, thickness, cv2.LINE_AA)
        for i, point in enumerate(points):
            radius = 5 if i in (0, 4, 8, 12, 16, 20) else 4
            cv2.circle(image, point, radius + 2, outline, -1, cv2.LINE_AA)
            cv2.circle(image, point, radius, (255, 255, 255), -1, cv2.LINE_AA)
    ok, jpeg = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return base64.b64encode(jpeg).decode('ascii') if ok else None


def main():
    def stop_worker(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop_worker)
    parser = argparse.ArgumentParser()
    parser.add_argument('--camera', choices=('opencv', 'picamera2'), default='opencv')
    parser.add_argument('--index', type=int, default=0)
    parser.add_argument('--opencv-backend', choices=('auto', 'dshow'), default='auto')
    parser.add_argument('--model', default=str(Path(__file__).parent / 'models/hand_landmarker.task'))
    parser.add_argument('--hand-control', action='store_true')
    parser.add_argument('--hands-off', action='store_true')
    parser.add_argument('--studio-preview', action='store_true')
    args = parser.parse_args()
    camera = None
    def make_processor():
        from gesture.landmark_processor import LandmarkProcessor
        return LandmarkProcessor(args.model)
    studio = args.studio_preview and os.getenv('MINDMATE_SHARE_CAMERA') == '1'
    hands = HandInference(make_processor, studio=studio)
    control = HandControl(enabled=not args.hands_off)
    if args.hand_control:
        threading.Thread(target=control.read, args=(control_lines(sys.stdin),), daemon=True, name='HandControl').start()
    camera_python = os.getenv('MINDMATE_GESTURE_CAMERA_PYTHON')
    piped_camera = args.camera == 'picamera2' and bool(camera_python)
    presence = None
    if (os.getenv('MINDMATE_PROFILE', '').strip().lower() == 'pi'
            and os.getenv('MINDMATE_SHARE_CAMERA') == '1'
            and os.getenv('MINDMATE_PI_SCENE_VARIANT', 'v3_5') == 'v3_5'):
        from gesture.scene_presence import ScenePresence
        presence = ScenePresence()
    try:
        if piped_camera:
            from gesture.camera_pipe import CameraPipe
            camera = CameraPipe(camera_python, args.index)
        elif args.camera == 'picamera2':
            from picamera2 import Picamera2
            from gesture.picamera_capture import configure_camera
            camera = Picamera2(args.index)
            configure_camera(camera, args.index)
            camera.start()
        else:
            import cv2
            camera = cv2.VideoCapture(args.index, cv2.CAP_DSHOW if args.opencv_backend == 'dshow' else cv2.CAP_ANY)
            if not camera.isOpened():
                raise RuntimeError('camera could not be opened')
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        emit('ready')
        last_shared_frame = 0.0
        while True:
            if piped_camera:
                frame, captured_at = camera.read()
            elif args.camera == 'picamera2':
                frame = camera.capture_array('main')
            else:
                ok, frame = camera.read()
                if not ok:
                    raise RuntimeError('camera frame unavailable')
                frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            if not piped_camera:
                captured_at = time.monotonic()
            if time.monotonic() - captured_at > 0.5:
                hands.gate.update(False, captured_at)
                continue
            enabled, epoch = control.snapshot()
            hand, opened, stopped = hands.process(frame, captured_at, enabled, epoch)
            # A mode change can arrive during inference. Never publish its old STOP.
            if control.snapshot() == (enabled, epoch):
                emit('status', captured_at=captured_at, hand=hand, open_hand=opened, clipped=hands.clipped,
                     hand_enabled=enabled, mode_id=epoch, hand_frames=hands.frames)
                if stopped:
                    emit('stop', captured_at=captured_at, mode_id=epoch)
            if os.getenv('MINDMATE_SHARE_CAMERA') == '1' and captured_at-last_shared_frame >= .18:
                import cv2
                last_shared_frame = captured_at
                bgr = cv2.cvtColor(frame,cv2.COLOR_RGB2BGR)
                ok, jpeg = cv2.imencode('.jpg',bgr,[cv2.IMWRITE_JPEG_QUALITY,75])
                if ok:
                    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                    signature = cv2.resize(gray,(8,8)).reshape(-1).tolist()
                    extra = {} if presence is None else {'presence': presence.observe(bgr, gray, captured_at)}
                    emit('frame', captured_at=captured_at,
                         timestamp=time.time()-(time.monotonic()-captured_at),
                         jpeg=base64.b64encode(jpeg).decode('ascii'),signature=signature, **extra)
            if studio:
                preview = studio_jpeg(frame, hands.landmarks, opened)
                if preview:
                    emit('studio', captured_at=captured_at, jpeg=preview, hand=hand,
                         hold_seconds=hands.hold_seconds, progress=hands.hold_progress())
            time.sleep(max(0, 0.1 - (time.monotonic() - captured_at)))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        emit('error', message=f'{type(exc).__name__}: {exc}')
    finally:
        if presence is not None:
            presence.close()
        if camera is not None:
            if args.camera == 'picamera2':
                camera.close()
            else:
                camera.release()
        hands.close()


if __name__ == '__main__':
    main()
