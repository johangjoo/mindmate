"""Optional, isolated CJS camera worker for a single voice session."""
from __future__ import annotations

import base64
import json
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


class GestureInput:
    def __init__(self, *, python=None, camera='opencv', index=0, model=None,
                 controllable=False, hand_enabled=True, studio=False):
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
        self.studio = studio
        self._studio_frame = None
        if studio:
            self.command.append('--studio-preview')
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
    def from_env(cls, *, profile_name='pc', controllable=False, hand_enabled=True):
        from config import read_bool_env
        if not read_bool_env('MINDMATE_GESTURE_ENABLED', False):
            return None
        camera = os.getenv('MINDMATE_GESTURE_CAMERA',
                           'picamera2' if profile_name == 'pi' else 'opencv').strip().lower()
        if camera not in ('opencv', 'picamera2'):
            raise ValueError('MINDMATE_GESTURE_CAMERA must be opencv or picamera2')
        return cls(python=os.getenv('MINDMATE_GESTURE_PYTHON') or None, camera=camera,
                   index=int(os.getenv('MINDMATE_GESTURE_CAMERA_INDEX', '0')),
                   model=os.getenv('MINDMATE_GESTURE_MODEL') or None,
                   controllable=controllable, hand_enabled=hand_enabled)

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
                            self.frames.append(event)
                    except (KeyError,ValueError,TypeError):
                        continue
                elif event.get('type') == 'studio' and self.studio and self.share_frames:
                    self._receive_studio(event)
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
                            self._status = (at, event.get('hand') is True, event.get('open_hand') is True,
                                            event.get('clipped') is True)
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

    def _receive_studio(self, event):
        # Preview pixels belong only to the local viewer, not frames/frame_triplet.
        try:
            at = float(event['captured_at'])
            progress = float(event['progress'])
            hold = float(event['hold_seconds'])
            if not (0 <= time.monotonic() - at <= 1 and 0 <= progress <= 1
                    and .1 <= hold <= 3 and 0 < len(event['jpeg']) <= 800000):
                return
            jpeg = base64.b64decode(event['jpeg'], validate=True)
        except (KeyError, ValueError, TypeError, OverflowError):
            return
        if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
            return
        with self.frame_lock:
            if self._closing or at < self._frames_since:
                return
            if self._studio_frame and at <= self._studio_frame['captured_at']:
                return
            self._studio_frame = dict(captured_at=at, jpeg=jpeg, hand=event.get('hand') is True,
                                      progress=progress, hold_seconds=hold)

    def latest_studio(self):
        with self.frame_lock:
            frame = self._studio_frame
            if frame and not self._closing and not self.error and 0 <= time.monotonic() - frame['captured_at'] <= 1:
                return dict(frame)
            return None

    def clear_stops(self):
        with self._event_lock:
            while True:
                try:
                    self.events.get_nowait()
                except queue.Empty:
                    break

    def set_hand_enabled(self, enabled):
        if not self.controllable:
            raise RuntimeError('hand mode control is not enabled')
        with self._event_lock:
            if self.hand_enabled == enabled:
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
            self._studio_frame = None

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
        if len(status) > 3 and status[1] and status[3]:
            return 'clipped'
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
