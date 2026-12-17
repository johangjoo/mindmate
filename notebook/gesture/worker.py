"""One local camera owner. JSON events only; no images or recordings on disk."""
import argparse
import base64
import json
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
    def __init__(self, factory, *, diagnostics=True):
        self.factory = factory
        self.diagnostics_enabled = diagnostics
        self.processor = None
        self.epoch = None
        self.gate = StopGate()
        self.frames = 0
        self.stop_count = 0
        self.last_stop_at = None
        self._diagnostics = None
        self._diagnostic_frame = None
        self._diagnostic_at = None

    def process(self, frame, captured_at, enabled, epoch):
        self._diagnostics = self._diagnostic_frame = self._diagnostic_at = None
        if epoch != self.epoch:
            self.epoch = epoch
            self.gate = StopGate()
            self.stop_count = 0
            self.last_stop_at = None
        if not enabled:
            self.close()
            return False, False, False
        if self.processor is None:
            self.processor = self.factory()
        started = time.perf_counter()
        result = self.processor.process_rgb(frame, int(captured_at * 1000))
        self.frames += 1
        fresh = 0 <= time.monotonic() - captured_at <= .5
        opened = bool(result['stop']['detected'])
        stop = self.gate.update(opened if fresh else False, captured_at)
        if stop:
            self.stop_count += 1
            self.last_stop_at = captured_at
        # This is a view of the existing gate, not a second gesture policy.
        shape = getattr(frame, 'shape', ())
        points = result['landmarks']
        if self.diagnostics_enabled and fresh and len(shape) == 3 and len(points) in (0, 21):
            processing_ms = result.get('processing_ms', (time.perf_counter()-started)*1000)
            hold = (max(0.0, captured_at-self.gate.started_at)
                    if opened and self.gate.started_at is not None else 0.0)
            self._diagnostics = dict(mode_id=epoch, width=int(shape[1]), height=int(shape[0]),
                landmarks=[dict(p) for p in points], candidate=opened, latched=self.gate.latched,
                hold_s=round(min(self.gate.hold_seconds, hold), 3), hold_target_s=self.gate.hold_seconds,
                stop_count=self.stop_count, last_stop_at=self.last_stop_at,
                reason=result['stop'].get('reason', '') if points else '손 감지 안 됨',
                processing_ms=processing_ms)
            self._diagnostic_frame, self._diagnostic_at = frame, captured_at
        return bool(result['landmarks']), opened, stop

    def diagnostics_for(self, frame, captured_at, enabled, epoch):
        if (not enabled or epoch != self.epoch or self._diagnostics is None
                or frame is not self._diagnostic_frame or captured_at != self._diagnostic_at
                or not 0 <= time.monotonic()-captured_at <= .5):
            return None
        return dict(self._diagnostics, landmarks=[dict(p) for p in self._diagnostics['landmarks']])

    def close(self):
        self._diagnostics = self._diagnostic_frame = self._diagnostic_at = None
        if self.processor is not None:
            self.processor.close()
            self.processor = None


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
    args = parser.parse_args()
    camera = None
    def make_processor():
        from gesture.landmark_processor import LandmarkProcessor
        return LandmarkProcessor(args.model)
    hands = HandInference(make_processor, diagnostics=os.getenv('MINDMATE_SHARE_CAMERA') == '1')
    control = HandControl(enabled=not args.hands_off)
    if args.hand_control:
        threading.Thread(target=control.read, args=(control_lines(sys.stdin),), daemon=True, name='HandControl').start()
    camera_python = os.getenv('MINDMATE_GESTURE_CAMERA_PYTHON')
    piped_camera = args.camera == 'picamera2' and bool(camera_python)
    try:
        if piped_camera:
            from gesture.camera_pipe import CameraPipe
            camera = CameraPipe(camera_python, args.index)
        elif args.camera == 'picamera2':
            from picamera2 import Picamera2
            camera = Picamera2(args.index)
            # Picamera2's BGR888 gives an RGB byte array (libcamera naming).
            camera.configure(camera.create_video_configuration(main={'size': (640, 480), 'format': 'BGR888'},
                                                                buffer_count=2))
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
                emit('status', captured_at=captured_at, hand=hand, open_hand=opened,
                     hand_enabled=enabled, mode_id=epoch, hand_frames=hands.frames)
                if stopped:
                    emit('stop', captured_at=captured_at, mode_id=epoch)
            if os.getenv('MINDMATE_SHARE_CAMERA') == '1' and captured_at-last_shared_frame >= .18:
                import cv2
                last_shared_frame = captured_at
                bgr = cv2.cvtColor(frame,cv2.COLOR_RGB2BGR)
                ok, jpeg = cv2.imencode('.jpg',bgr,[cv2.IMWRITE_JPEG_QUALITY,75])
                if ok:
                    signature = cv2.resize(cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY),(8,8)).reshape(-1).tolist()
                    fields = {}
                    if control.snapshot() == (enabled, epoch):
                        diagnostics = hands.diagnostics_for(frame, captured_at, enabled, epoch)
                        if diagnostics is not None:
                            fields['hand_diagnostics'] = diagnostics
                    emit('frame', captured_at=captured_at,
                         timestamp=time.time()-(time.monotonic()-captured_at),
                         jpeg=base64.b64encode(jpeg).decode('ascii'), signature=signature, **fields)
            time.sleep(max(0, 0.1 - (time.monotonic() - captured_at)))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        emit('error', message=f'{type(exc).__name__}: {exc}')
    finally:
        if camera is not None:
            if args.camera == 'picamera2':
                camera.close()
            else:
                camera.release()
        hands.close()


if __name__ == '__main__':
    main()
