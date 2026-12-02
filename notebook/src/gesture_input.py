"""Optional, isolated CJS camera worker for a single voice session."""
from __future__ import annotations

import json
import base64
import binascii
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from collections import deque

ROOT = Path(__file__).resolve().parents[1]


def _finite_number(value, minimum, maximum):
    return type(value) in (int, float) and minimum <= value <= maximum and math.isfinite(value)


def _hand_diagnostics(data, captured_at):
    """Copy only bounded telemetry; a malformed overlay never rejects a raw frame."""
    if not isinstance(data, dict):
        return None
    try:
        if (type(data['mode_id']) is not int or not 0 <= data['mode_id'] < 2**53
                or any(type(data[k]) is not int or not 1 <= data[k] <= 1280 for k in ('width', 'height'))
                or type(data['candidate']) is not bool or type(data['latched']) is not bool
                or not _finite_number(data['hold_s'], 0, 1)
                or not _finite_number(data['hold_target_s'], 1, 1)
                or type(data['stop_count']) is not int or not 0 <= data['stop_count'] <= 2**31-1
                or not isinstance(data['reason'], str) or len(data['reason']) > 1000
                or not _finite_number(data['processing_ms'], 0, 60000)):
            return None
        points = data['landmarks']
        if not isinstance(points, list) or len(points) not in (0, 21):
            return None
        if any(not isinstance(p, dict) or any(not _finite_number(p[k], -4, 4) for k in ('x', 'y', 'z'))
               for p in points):
            return None
        stopped_at = data['last_stop_at']
        if (stopped_at is not None and not _finite_number(stopped_at, 0, captured_at)
                or (data['stop_count'] == 0) != (stopped_at is None)
                or data['candidate'] and not points
                or not data['candidate'] and data['hold_s'] != 0
                or data['latched'] and data['stop_count'] == 0):
            return None
        fields = ('mode_id', 'width', 'height', 'candidate', 'latched', 'hold_s', 'hold_target_s',
                  'stop_count', 'last_stop_at', 'reason', 'processing_ms')
        return dict(((key, data[key]) for key in fields),
                    landmarks=[{key: p[key] for key in ('x', 'y', 'z')} for p in points])
    except (KeyError, TypeError, ValueError):
        return None


class GestureInput:
    def __init__(self, *, python=None, camera='opencv', index=0, model=None,
                 controllable=False, hand_enabled=True):
        self.command = [python or sys.executable, '-u', '-m', 'gesture.worker',
                        '--camera', camera, '--index', str(index), '--model',
                        str(model or ROOT / 'gesture/models/hand_landmarker.task')]
        self.controllable = controllable
        self.hand_enabled = hand_enabled
        self.hand_ack = None
        self.hand_frames = 0
        self._hand_epoch = 0
        self._hand_since = time.monotonic()
        self._event_lock = threading.RLock()
        if controllable:
            self.command.append('--hand-control')
        if not hand_enabled:
            self.command.append('--hands-off')
        self.process = None
        self.reader = None
        self.events = queue.Queue(maxsize=1)
        self.error = None
        self._closing = False
        self._status = None
        self._last_stop = float('-inf')
        self.frames = deque(maxlen=80)
        self.frame_lock = threading.Lock()
        self._frames_since = 0.0
        self.last_scene_change = 0.0
        self.share_frames = False

    @classmethod
    def from_env(cls, *, profile_name='pc'):
        from config import read_bool_env
        if not read_bool_env('MINDMATE_GESTURE_ENABLED', False):
            return None
        camera = os.getenv('MINDMATE_GESTURE_CAMERA',
                           'picamera2' if profile_name == 'pi' else 'opencv').strip().lower()
        if camera not in ('opencv', 'picamera2'):
            raise ValueError('MINDMATE_GESTURE_CAMERA must be opencv or picamera2')
        return cls(python=os.getenv('MINDMATE_GESTURE_PYTHON') or None, camera=camera,
                   index=int(os.getenv('MINDMATE_GESTURE_CAMERA_INDEX', '0')),
                   model=os.getenv('MINDMATE_GESTURE_MODEL') or None)

    def start(self):
        if self.process is not None:
            return
        try:
            self.process = subprocess.Popen(self.command, cwd=ROOT,
                stdin=subprocess.PIPE if self.controllable else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                env=dict(os.environ, PYTHONUTF8='1', MINDMATE_SHARE_CAMERA='1' if self.share_frames else '0'),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.reader = threading.Thread(target=self._read, daemon=True, name='GestureEvents')
            self.reader.start()
            if self.controllable and self._hand_epoch:
                self.process.stdin.write(json.dumps(dict(type='hands', enabled=self.hand_enabled,
                                                        mode_id=self._hand_epoch))+'\n')
                self.process.stdin.flush()
        except OSError as exc:
            self.error = str(exc)

    def _read(self):
        try:
            for line in self.process.stdout:
                if len(line) > 850000:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get('type') == 'frame' and self.share_frames:
                    from proactive.runtime import scene_distance
                    try:
                        if not (0 <= time.monotonic()-float(event['captured_at']) <= 2
                                and math.isfinite(float(event['timestamp']))
                                and len(event['signature'])==64 and len(event['jpeg'])<=800000
                                and all(type(v) is int and 0<=v<=255 for v in event['signature'])):
                            continue
                        with self.frame_lock:
                            if event['captured_at'] < self._frames_since or self._closing:
                                continue
                            if self.frames and event['captured_at'] <= self.frames[-1]['captured_at']:
                                continue
                            if self.frames and scene_distance(self.frames[-1]['signature'],event['signature'])>.08:
                                self.last_scene_change = event['captured_at']
                            diagnostics = _hand_diagnostics(event.get('hand_diagnostics'), event['captured_at'])
                            event.pop('hand_diagnostics', None)
                            if diagnostics is not None:
                                event['hand_diagnostics'] = diagnostics
                            self.frames.append(event)
                    except (KeyError,ValueError,TypeError):
                        continue
                elif event.get('type') == 'error':
                    self.error = str(event.get('message', 'gesture error'))
                elif event.get('type') == 'status':
                    try:
                        at = float(event['captured_at'])
                    except (KeyError, ValueError, TypeError):
                        continue
                    with self._event_lock:
                        if self.controllable and (event.get('mode_id') != self._hand_epoch or at < self._hand_since):
                            continue
                        if math.isfinite(at):
                            self._status = (at, event.get('hand') is True, event.get('open_hand') is True)
                            self.hand_ack = event.get('hand_enabled') is True
                            if type(event.get('hand_frames')) is int:
                                self.hand_frames = event['hand_frames']
                elif event.get('type') == 'stop':
                    try:
                        at = float(event['captured_at'])
                    except (TypeError, ValueError, KeyError):
                        continue
                    if not math.isfinite(at):
                        continue
                    with self._event_lock:
                        if self.controllable and (not self.hand_enabled or
                                event.get('mode_id') != self._hand_epoch or at < self._hand_since):
                            continue
                        self._last_stop = at
                        self.clear_stops()
                        self.events.put_nowait(at)
        finally:
            if not self._closing and self.error is None:
                self.error = 'gesture worker exited; check model and optional dependencies'

    def latest_frame(self):
        with self.frame_lock:
            return dict(self.frames[-1]) if self.frames else None

    def hand_preview(self):
        """Return one fresh raw JPEG and its own landmarks in the current hand epoch."""
        with self._event_lock:
            if not self.hand_enabled or self.error or self._closing:
                return None
            with self.frame_lock:
                frame = self.frames[-1] if self.frames else None
                if frame is None:
                    return None
                at, timestamp, jpeg = frame.get('captured_at'), frame.get('timestamp'), frame.get('jpeg')
                if (not _finite_number(at, self._hand_since, time.monotonic())
                        or not 0 <= time.monotonic()-at <= 1
                        or not _finite_number(timestamp, 0, 2**53)
                        or not isinstance(jpeg, str) or not 1 <= len(jpeg) <= 800000):
                    return None
                diagnostics = _hand_diagnostics(frame.get('hand_diagnostics'), at)
                if (diagnostics is None or diagnostics['mode_id'] != self._hand_epoch
                        or diagnostics['last_stop_at'] is not None and diagnostics['last_stop_at'] < self._hand_since):
                    return None
                try:
                    raw = base64.b64decode(jpeg, validate=True)
                except (ValueError, binascii.Error):
                    return None
                if not raw.startswith(b'\xff\xd8') or not raw.endswith(b'\xff\xd9'):
                    return None
                return dict(captured_at=at, timestamp=timestamp, jpeg=jpeg, hand_diagnostics=diagnostics)

    def clear_stops(self):
        with self._event_lock:
            while True:
                try:
                    self.events.get_nowait()
                except queue.Empty:
                    break

    def set_hand_enabled(self, enabled, *, reset=False):
        if not self.controllable:
            raise RuntimeError('hand mode control is not enabled')
        with self._event_lock:
            if self.hand_enabled == enabled and not reset:
                return
            self.hand_enabled = bool(enabled)
            self._hand_epoch += 1
            self._hand_since = time.monotonic()
            self.hand_ack = None
            self._status = None
            self._last_stop = float('-inf')
            self.clear_stops()
            if self.process is not None and not self._closing:
                try:
                    self.process.stdin.write(json.dumps(dict(type='hands', enabled=self.hand_enabled,
                                                            mode_id=self._hand_epoch))+'\n')
                    self.process.stdin.flush()
                except (OSError, ValueError):
                    self.error = 'camera mode control unavailable'

    def clear_frames(self):
        with self.frame_lock:
            self._frames_since = time.monotonic()
            self.frames.clear()

    def frame_progress(self):
        with self.frame_lock:
            if not self.frames or not 0 <= time.monotonic()-self.frames[-1]['captured_at'] <= 2:
                return dict(count=0, seconds=0)
            span = max(0, self.frames[-1]['captured_at']-self.frames[0]['captured_at'])
        ready = self.frame_triplet() is not None
        return dict(count=3 if ready else 2 if span >= 5 else 1, seconds=round(min(10, span), 1))

    def frame_triplet(self):
        with self.frame_lock:
            if not self.frames or not 0 <= time.monotonic()-self.frames[-1]['captured_at'] <= 2:
                return None
            now = self.frames[-1]['captured_at']
            selected = [min(self.frames,key=lambda f:abs(f['captured_at']-now-offset)) for offset in (-10,-5,0)]
            if any(abs(f['captured_at']-now-offset)>.25 for f,offset in zip(selected,(-10,-5,0))):
                return None
            return [dict(f) for f in selected]

    def display_state(self):
        if self._closing:
            return 'off'
        if self.error:
            return 'error'
        status = self._status
        if status is None:
            return 'starting'
        now = time.monotonic()
        if not 0 <= now - status[0] <= 1:
            return 'stale'
        if 0 <= now - self._last_stop <= 1:
            return 'stop'
        return 'open' if status[2] else 'hand' if status[1] else 'ready'

    def take_stop(self, *, not_before=0.0):
        with self._event_lock:
            try:
                at = self.events.get_nowait()
            except queue.Empty:
                return False
            if self.controllable and (not self.hand_enabled or at < self._hand_since):
                return False
            return at >= not_before and 0 <= time.monotonic() - at <= 0.5

    def close(self):
        self._closing = True
        self.clear_stops()
        self.clear_frames()
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
            if self.reader is not None:
                self.reader.join(timeout=1)
            self.process.stdout.close()
            if self.controllable and self.process.stdin:
                self.process.stdin.close()
        self.clear_frames()
