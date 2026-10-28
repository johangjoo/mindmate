"""본 앱에서 기존 기억·센서·음성 경로의 수명을 관리하는 선택적 VLM 서비스."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone, time as wall_time
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable
from uuid import uuid4

from .agent import ProactiveAgent
from .clock import SystemClock, utc
from .config import Settings
from .frame_quality import QualityGuard
from .laptop import LaptopSettings, enable_device_dependencies
from .laptop_voice import LaptopVoice, play_pcm
from .memory import RemoteMemoryAdapter
from .models import DeliveryReceipt, DeliveryStatus, jsonable
from .output import CallbackOutputAdapter, RealtimeOutputAdapter
from .predictor import RestEvidencePredictor
from .runtime import ProactiveRuntime, local_path
from .storage import SQLiteStore
from .vlm_config import VLMSettings
from .vlm_context import SceneObservation, TemporalContext
from .vlm_frames import LatestFrame
from .vlm_process import VLMProcess

PROJECT = Path(__file__).resolve().parents[1]


class ProactiveService:
    """카메라/추론/판단은 각 worker에서 수행한다. 실패는 본 앱 밖으로 전파하지 않는다.

    카메라 소유자가 이미 있는 호스트는 start(own_sensors=False) 후 publish_frame와
    agent.ingest를 호출한다. 이때 다른 카메라나 마이크를 추가로 열지 않는다.
    """

    def __init__(self, settings: VLMSettings, session: Any, *, memory=None, store=None,
                 clock=None, voice=None, emit: Callable[[dict], None] | None = None,
                 agent_settings: Settings | None = None, device_settings: LaptopSettings | None = None) -> None:
        self.settings, self.session = settings, session
        self.clock = clock or SystemClock()
        self.emit = emit or (lambda event: print('[Proactive] ' + json.dumps(event, ensure_ascii=False), flush=True))
        self.stop = threading.Event()
        self.dialogue_lock = threading.RLock()
        self._threads = []
        self._started = False
        self._closed = False
        self._user_at = None
        self._speaking = False
        self._last_published = None
        self.last_frame_at = None
        self.frame_error = 'camera_starting'
        self.model_state = 'disabled' if not settings.enabled else 'starting'
        self.last_error = None
        self.last_inference = None
        self.last_decision = None
        self.next_analysis_at = None
        self.temporal = TemporalContext(settings)
        self.frames = LatestFrame(settings, QualityGuard())
        self.worker = VLMProcess(settings)
        self.devices = device_settings or replace(LaptopSettings(), semantic_models=False)
        if memory is None:
            if __package__.startswith('mindmate.'):
                from ..config import DEFAULT_USER_ID
            else:
                from config import DEFAULT_USER_ID
            memory = RemoteMemoryAdapter.from_mindmate(DEFAULT_USER_ID)
            # 사용자 전환 때 이전 사람의 미전달 알림을 복원하지 않는다.
            identity = hashlib.sha256(DEFAULT_USER_ID.encode()).hexdigest()[:12]
            path = Path(settings.database)
            database = str(path.with_name(path.stem + '-' + identity + path.suffix))
        else:
            database = settings.database
        self.store = store or SQLiteStore(local_path(database))
        with self.store.transaction():
            self.store.connection.execute('''CREATE TABLE IF NOT EXISTS scene_observations (
                id INTEGER PRIMARY KEY, captured_at TEXT NOT NULL, received_at TEXT NOT NULL,
                applied INTEGER NOT NULL, payload TEXT NOT NULL)''')
        self.voice = voice or LaptopVoice(self.devices, self._emit_voice, play=self._play)
        policy = agent_settings or Settings()
        policy = replace(policy, require_sound_features=True, require_motion_features=False,
                         sound_block_rms=self.devices.sound_block_rms)
        output = RealtimeOutputAdapter(self.voice.send_event, self.voice.is_ready)
        self._output = output
        self.agent = ProactiveAgent(memory, CallbackOutputAdapter(self._deliver), self.store, self.clock, policy,
            predictor=RestEvidencePredictor(policy, self.temporal, self.clock),
            intervention_gate=self.block_reason, situation_provider=self.situation)
        self.agent.sensor_profile = {'profile_version': 'qwen3-vl-rest-v1', 'model': settings.model_id,
                                     'quantization': settings.quantization, 'raw_recording': False}
        self.runtime = ProactiveRuntime(self.agent)
        self.voice.runtime = self.runtime

    def situation(self) -> dict:
        return {**self.temporal.evaluate(self.clock.now()), 'model_state': self.model_state,
                'model': self.settings.model_id, 'last_error': self.last_error}

    def block_reason(self) -> str | None:
        """질문, YES 뒤 알림, 실제 재생 직전에 같은 조건을 다시 확인한다."""
        now = utc(self.clock.now())
        if self.stop.is_set() or not self.settings.enabled or self.model_state != 'ready':
            return 'VLM 관측 서비스가 준비되지 않았습니다.'
        if (not self.session.is_connected or not self.session.is_session_configured
                or self.session.is_responding or getattr(self.session, 'agent_mode_switch_requested', False)):
            return '본 앱의 연결/일반 대화가 진행 중입니다.'
        if self._user_at is not None and (now-self._user_at).total_seconds() < self.settings.conversation_hold_seconds:
            return '일반 대화 뒤 대기 시간을 적용합니다.'
        if self.frame_error or self.last_frame_at is None or not 0 <= (now-self.last_frame_at).total_seconds() <= self.settings.frame_max_age_seconds:
            return '최신 유효 카메라 프레임이 없습니다.'
        if self.settings.dnd_start:
            local = now.astimezone(timezone(timedelta(hours=self.settings.timezone_offset_hours))).time().replace(tzinfo=None)
            start, end = wall_time.fromisoformat(self.settings.dnd_start), wall_time.fromisoformat(self.settings.dnd_end)
            if (start <= local < end if start < end else local >= start or local < end):
                return '사용자 방해 금지 시간입니다.'
        context = self.temporal.evaluate(now)
        return None if context['rest_candidate'] else context['reason']

    def _deliver(self, message) -> DeliveryReceipt:
        with self.dialogue_lock:
            reason = self.block_reason()
            if reason:
                return DeliveryReceipt(DeliveryStatus.FAILED, reason)
            return self._output.deliver(message)

    def _play(self, pcm: bytes, device: int | None, stop: threading.Event) -> bool:
        # 일반 사용자 입력은 스피커 사용 중 전송되지 않는다. gate 재검사는 이 lock 안이다.
        with self.dialogue_lock:
            if self.block_reason():
                return False
            self._speaking = True
            try:
                return play_pcm(pcm, device, stop)
            finally:
                self._speaking = False

    def _emit_voice(self, event: dict) -> None:
        if event.get('type') in ('voice_error', 'playback_error'):
            self.last_error = event.get('error')
        self.emit(event)

    def publish_frame(self, frame: Any, captured_at: datetime) -> None:
        """최신 단일 슬롯에 1초 간격으로 공유한다. 장치 read 실패는 즉시 기존 후보를 무효화한다."""
        if self.stop.is_set():
            return
        if (frame is not None and self._last_published is not None
                and (captured_at-self._last_published).total_seconds() < self.settings.camera_interval_seconds):
            return
        self._last_published = captured_at
        accepted = self.frames.publish(frame, captured_at)
        self.last_frame_at = captured_at
        self.frame_error = self.frames.error
        if not accepted:
            self.temporal.invalidate(captured_at, self.frame_error or 'invalid_frame')

    def _save_observation(self, at: datetime, payload: dict, applied: bool) -> None:
        with self.store.transaction():
            self.store.connection.execute('''INSERT INTO scene_observations
                (captured_at,received_at,applied,payload) VALUES (?,?,?,?)''',
                (utc(at).isoformat(), utc(self.clock.now()).isoformat(), int(applied),
                 json.dumps(jsonable(payload), ensure_ascii=False, allow_nan=False)))

    def accept_observation(self, observation: SceneObservation, metrics: dict) -> bool:
        applied = self.temporal.add(observation, self.clock.now())
        self.last_inference = metrics
        self._save_observation(observation.timestamp, {'observation': jsonable(observation), 'metrics': metrics,
                               'model': self.settings.model_id, 'temporal': self.situation()}, applied)
        return applied

    def parse_observation(self, raw: str, captured_at: datetime) -> SceneObservation:
        """단일 프레임 호스트가 사용하는 관측 계약."""
        return SceneObservation.parse(raw, captured_at)

    def start(self, *, own_sensors: bool = True) -> None:
        if self._started or self._closed or not self.settings.enabled:
            return
        self._started = True
        # 실험 기본 차단 서명은 선택적 데이터다. 검사기는 실험 코드에 의존하지 않는다.
        enable_device_dependencies()
        # CPU 사람 검출이 많은 OpenCV worker를 점유하면 동시 VLM 추론이 늦어진다.
        # 센서/추론 thread를 시작하기 전에 프로세스 내 OpenCV 병렬성을 제한한다.
        import cv2
        cv2.setNumThreads(1)
        reference = PROJECT / self.settings.blocked_reference
        if self.settings.blocked_reference and reference.is_file():
            import numpy as np
            self.frames.guard.reference = np.asarray(json.loads(reference.read_text())['signature'], dtype=float)
        functions = [self._vlm_loop, self._decision_loop]
        if own_sensors:
            functions.append(self._sensor_loop)
        else:
            functions.append(self._voice_start)
        for function in functions:
            worker = threading.Thread(target=function, daemon=True, name='Proactive' + function.__name__)
            self._threads.append(worker)
            worker.start()

    def _voice_start(self) -> None:
        try:
            self.voice.connect()
        except Exception as exc:
            self.last_error = type(exc).__name__
            self.emit({'type': 'voice_unavailable', 'error': self.last_error})

    def _sensor_loop(self) -> None:
        from .laptop_sensors import LaptopSensors
        sensors = None
        try:
            sensors = LaptopSensors(self.devices, frame_sink=self.publish_frame)
            self._voice_start()
            while not self.stop.is_set():
                snapshots, _ = sensors.read(self.voice)
                for snapshot in snapshots:
                    self.agent.ingest(snapshot)
                self.stop.wait(.05)
        except Exception as exc:
            self.last_error = type(exc).__name__
            self.temporal.invalidate(self.clock.now(), 'sensor_unavailable')
            self.frame_error = 'sensor_unavailable'
            self.emit({'type': 'sensor_unavailable', 'error': self.last_error})
        finally:
            if sensors is not None:
                sensors.close()

    def _vlm_loop(self) -> None:
        last_at = None
        try:
            self.model_state = 'loading'
            self.worker.start()
            self.model_state = 'ready'
            self.emit({'type': 'vlm_ready', 'metadata': self.worker.metadata})
            last_at, due = None, 0.0
            while not self.stop.is_set():
                now = time.monotonic()
                if now < due:
                    self.stop.wait(min(due-now, .2))
                    continue
                frame = self.frames.latest(self.clock.now())
                if frame is None or frame[1] == last_at:
                    self.stop.wait(.1)
                    continue
                image, last_at = frame
                due = now + self.settings.inference_interval_seconds
                self.next_analysis_at = utc(self.clock.now()) + timedelta(seconds=self.settings.inference_interval_seconds)
                result = self.worker.infer(image)
                if self.stop.is_set():
                    break
                try:
                    observation = self.parse_observation(result['raw'], last_at)
                    self.accept_observation(observation, result)
                except (ValueError, KeyError, TypeError) as exc:
                    self.temporal.invalidate(self.clock.now(), 'invalid_model_output')
                    self._save_observation(last_at, {'error': type(exc).__name__, 'metrics': result}, False)
        except Exception as exc:
            if self.stop.is_set():
                return
            self.last_error = getattr(exc, 'code', type(exc).__name__)
            self.model_state = 'failed'
            self.temporal.invalidate(self.clock.now(), 'vlm_failure')
            self._save_observation(last_at or self.clock.now(), {'error': self.last_error}, False)
            self.emit({'type': 'vlm_failed', 'error': self.last_error})
        finally:
            self.worker.close()
            if self.stop.is_set():
                self.model_state = 'stopped'

    def _decision_loop(self) -> None:
        last_status = 0.0
        while not self.stop.is_set():
            try:
                self.last_decision = self.agent.tick()
                if time.monotonic()-last_status >= self.settings.status_interval_seconds:
                    self.emit(self.status())
                    last_status = time.monotonic()
            except Exception as exc:
                self.last_error = type(exc).__name__
                self.emit({'type': 'decision_error', 'error': self.last_error})
            self.stop.wait(self.agent.settings.tick_interval_seconds)

    def status(self) -> dict:
        return {'type': 'proactive_status', **self.situation(),
                'decision': jsonable(self.last_decision), 'frame_error': self.frame_error,
                'latency_s': (self.last_inference or {}).get('latency_s'),
                'next_analysis_at': jsonable(self.next_analysis_at)}

    def handle_text(self, text: str) -> bool:
        """현재 질문에 연결된 콘솔 YES/NO만 소비한다. 일반 입력은 기존 본 앱으로 보낸다."""
        if self.stop.is_set():
            return False
        active = self.agent.permission.active()
        if active and active['state'] == 'AWAITING_RESPONSE' and self.voice.audio_ready():
            result = self.agent.handle_permission(active['probe_id'], text, response_id='console:' + uuid4().hex)
            if result.accepted and result.label.value != 'UNKNOWN':
                self.emit({'type': 'permission_response', **jsonable(result)})
                return True
        return False

    def submit_user_input(self, submit: Callable[[], None]) -> None:
        with self.dialogue_lock:
            self._user_at = utc(self.clock.now())
            submit()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.stop.set()
        self.worker.close()
        self.voice.close()
        for worker in self._threads:
            worker.join(timeout=5)
        if any(worker.is_alive() for worker in self._threads):
            # 원격 기억 조회가 늦게 끝나더라도 사용 중인 SQLite를 먼저 닫지 않는다.
            def finish():
                for worker in self._threads:
                    worker.join()
                self.store.close()
            threading.Thread(target=finish, daemon=True, name='ProactiveCleanup').start()
        else:
            self.store.close()
