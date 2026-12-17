"""Single, explicitly enabled local webcam for hand STOP and opt-in scenes."""
import asyncio
import sys
import time

from . import HOST
from gesture_input import GestureInput
from proactive.client import CompanionClient
from proactive.pi_runtime import PiProactiveRuntime
from proactive.runtime import scene_distance


class Camera:
    """The session owns a STOP reader, the window owns the camera lifetime."""
    def __init__(self, ui):
        self.ui = ui
        self.worker = None
        self.manual = None
        self.previous = None
        self.observed = 0.0
        self.motion_until = 0.0
        self._stop_applied_until = 0.0
        self.lock = asyncio.Lock()

    @property
    def error(self):
        return self.worker.error if self.worker else None

    def display_state(self):
        return self.worker.display_state() if self.worker else 'off'

    def studio_preview(self):
        if getattr(self.ui, 'studio', False) is not True or not self.worker:
            return None
        preview = self.worker.latest_studio()
        return preview['jpeg'] if preview else None

    def studio_state(self):
        if getattr(self.ui, 'studio', False) is not True:
            return {}
        worker = self.worker
        result = dict(studio_people=None, studio_stop_progress=0.0, studio_stop=False,
                      studio_hand=False, studio_hold_seconds=None,
                      studio_stop_applied=worker is not None and time.monotonic() < self._stop_applied_until)
        preview = worker.latest_studio() if worker else None
        if not preview:
            return result
        result.update(studio_hand=preview['hand'], studio_stop_progress=preview['progress'],
                      studio_hold_seconds=preview['hold_seconds'], studio_stop=worker.display_state() == 'stop')
        # Use the same local count and freshness limit as the proactive speech gate.
        frame = worker.latest_frame()
        presence = frame.get('presence') if frame else None
        if isinstance(presence, dict) and presence.get('ok') is True:
            at, people = presence.get('at'), presence.get('people')
            if (type(at) in (float, int) and 0 <= time.monotonic() - at <= 2
                    and type(people) is int and people >= 0):
                result['studio_people'] = people
        return result

    def start(self):
        # Called unconditionally by the audio session. Do not open the webcam.
        pass

    def close(self):
        # Closing one speech session must not change the user's camera choice.
        pass

    def interrupt(self):
        self.manual = time.monotonic()

    def take_stop(self, *, not_before=0.0):
        at, self.manual = self.manual, None
        button = at is not None and at >= not_before and 0 <= time.monotonic()-at <= .5
        detected = self.worker is not None and self.worker.take_stop(not_before=not_before)
        if detected and getattr(self.ui, 'studio', False) is True:
            # The session received the gesture. It may already be silent.
            self._stop_applied_until = time.monotonic() + 1.5
        return button or detected

    def sample(self):
        # An actual local change in luminance, followed by the existing Pi
        # person-count gate, substitutes for a PIR edge on the notebook.
        worker = self.worker
        if not worker:
            return
        frame = worker.latest_frame()
        state = worker.display_state()
        signal = 'starting'
        if worker.error:
            signal = 'error'
        elif frame and 0 <= time.monotonic() - frame['captured_at'] <= 2:
            if frame['captured_at'] > self.observed:
                signature = frame['signature']
                if self.previous and scene_distance(self.previous, signature) > .025:
                    # Keep a short pulse through the slower schedule polling tick.
                    self.motion_until = frame['captured_at'] + 1.0
                self.previous, self.observed = signature, frame['captured_at']
            signal = 'motion' if time.monotonic() < self.motion_until else 'clear'
        self.ui.update(gesture=state, pir=signal, **self.studio_state())

    async def enable(self, index=0):
        async with self.lock:
            if self.worker:
                return
            hand = HOST / 'gesture/models/hand_landmarker.task'
            python = HOST / 'outputs/gesture-venv/Scripts/python.exe'
            if not hand.is_file():
                raise ValueError('손동작 모델을 찾을 수 없어요.')
            worker = GestureInput(python=str(python) if python.is_file() else sys.executable,
                                  model=hand, index=index, camera='opencv',
                                  studio=getattr(self.ui, 'studio', False) is True)
            worker.share_frames = True
            if sys.platform == 'win32':
                worker.command.extend(['--opencv-backend', 'dshow'])
            self.worker = worker
            worker.start()
            self.ui.update(camera_enabled=True, gesture=worker.display_state(), pir='starting',
                           **self.studio_state())

    async def disable(self):
        async with self.lock:
            worker, self.worker = self.worker, None
            self.manual = self.previous = None
            self.observed = self.motion_until = self._stop_applied_until = 0.0
            self.ui.update(camera_enabled=False, gesture='off', pir='off', **self.studio_state())
            if worker:
                await asyncio.to_thread(worker.close)


class Opportunities:
    """Manual scene checks and opt-in scheduled reminders share the Pi gates."""
    def __init__(self, ui, config, camera):
        self.ui, self.config, self.camera = ui, config, camera
        self.auto = None
        from pi_scene import PiSceneAnalysis
        self.manual = PiSceneAnalysis(config, ui)

    def toggle(self, enabled):
        if enabled == bool(self.auto):
            return
        camera = self.camera.worker
        if not camera or camera.error or self.ui.state['mode'] != 'idle':
            raise ValueError
        if self.manual.needs_camera or self.auto:
            raise ValueError
        root = HOST / 'gesture/models'
        if not all((root / name).is_file() for name in ('mobilenet.prototxt', 'mobilenet.caffemodel')):
            raise ValueError('인원 감지 모델이 필요해요.')
        cfg = self.config
        api = CompanionClient(cfg.memory_server_url, cfg.memory_user_id, cfg.memory_api_key,
                              'mindmate-notebook-product')
        rehearsal = getattr(self.ui, 'rehearsal', None) if getattr(self.ui, 'studio', False) is True else None
        if rehearsal is not None:
            from .rehearsal_schedule import RehearsalRuntime
            self.auto = RehearsalRuntime(rehearsal.schedule.client(api), camera, self.ui, cfg, speak=True)
        else:
            self.auto = PiProactiveRuntime(api, camera, self.ui, cfg, speak=True)
        self.auto.start()
        self.ui.update(auto_enabled=True, proactive='일정 확인 중')

    async def tick(self, engine):
        if not self.auto:
            await self.manual.tick(self.camera.worker)
        elif self.ui.state['mode'] == 'idle':
            offer = self.auto.take_offer()
            if offer is not None:
                self.auto.pending = None
                engine.start(proactive=self.auto, notification=offer)

    async def stop(self):
        runtime, self.auto = self.auto, None
        self.ui.take_scene_request()
        if runtime:
            # The window, not PiProactiveRuntime.close(), owns this same webcam.
            runtime.speak = False
            runtime.task.cancel()
            await asyncio.gather(runtime.task, return_exceptions=True)
            if runtime.scene.work:
                runtime.scene.work.cancel()
            await runtime.scene.close()
            self.ui.save_server_frequency = None
        if self.manual.work:
            self.manual.work.cancel()
            await asyncio.gather(self.manual.work, return_exceptions=True)
            self.manual.work = None
        await self.manual.cancel('camera_disabled')
        self.manual.status, self.manual.notice = 'idle', ''
        self.ui.update(auto_enabled=False, scene_auto=False, proactive='꺼짐', frequency_settings_version=None)
