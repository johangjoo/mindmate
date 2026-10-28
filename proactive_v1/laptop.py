"""노트북 장치와 기존 Agent의 수명을 묶는 실행 호스트."""

from dataclasses import dataclass, fields, replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4
from typing import Any

from .agent import ProactiveAgent
from .clock import SystemClock
from .config import Settings
from .memory import MockMemoryAdapter, RemoteMemoryAdapter
from .output import RealtimeOutputAdapter
from .runtime import ROOT, ProactiveRuntime, local_path
from .storage import SQLiteStore


@dataclass(frozen=True, slots=True)
class LaptopSettings:
    """장치 설정과 판단 설정을 분리한다. 장치 번호 None은 OS 기본 장치를 뜻한다."""
    camera_index: int = 0
    microphone_index: int | None = None
    speaker_index: int | None = None
    camera_interval_seconds: float = .2
    audio_block_seconds: float = .1
    audio_max_age_seconds: float = 1.0
    sound_block_rms: float = .015
    echo_tail_seconds: float = .3
    max_output_seconds: float = 25.0
    vad_threshold: float = .5
    voice: str = 'coral'
    transcription_model: str = 'gpt-4o-mini-transcribe'
    semantic_models: bool = True
    pose_interval_seconds: float = .5
    pose_dwell_seconds: float = 2.0

    def __post_init__(self) -> None:
        if type(self.semantic_models) is not bool:
            raise ValueError('semantic_models는 bool이어야 합니다.')
        for name in ('camera_index', 'microphone_index', 'speaker_index'):
            value = getattr(self, name)
            if (value is None and name == 'camera_index') or (value is not None and (type(value) is not int or value < 0)):
                raise ValueError(f'{name}은 음수가 아닌 정수여야 합니다.')
        limits = {'pose_interval_seconds': (.2, 1), 'pose_dwell_seconds': (.5, 10), 'camera_interval_seconds': (.05, 2), 'audio_block_seconds': (.02, .5),
                  'audio_max_age_seconds': (.2, 3), 'sound_block_rms': (.0001, 1),
                  'echo_tail_seconds': (0, 2), 'max_output_seconds': (1, 30), 'vad_threshold': (.01, 1)}
        for name, (low, high) in limits.items():
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{name}은 {low}..{high} 범위의 수여야 합니다.')
        for name in ('voice', 'transcription_model'):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f'{name}은 비어 있지 않은 문자열이어야 합니다.')

    @classmethod
    def from_json(cls, path: str | Path) -> 'LaptopSettings':
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or set(data) - {field.name for field in fields(cls)}:
            raise ValueError('노트북 설정에 알 수 없는 키가 있습니다.')
        return cls(**data)


def enable_device_dependencies() -> None:
    """작업 범위 안에 설치한 OpenCV만 선택적으로 사용한다. 평소 Mock 실행에는 불필요하다."""
    dependencies = ROOT / 'runtime' / 'deps'
    if dependencies.is_dir() and str(dependencies) not in sys.path:
        sys.path.insert(0, str(dependencies))


def print_event(event: dict[str, Any]) -> None:
    print(json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)


def check_devices(settings: LaptopSettings, seconds: float = 3) -> dict[str, Any]:
    """실제 카메라 프레임과 마이크 표본을 잠깐 읽는다. 저장/클라우드 전송/질문은 하지 않는다."""
    from .laptop_sensors import LaptopSensors
    sensors = LaptopSensors(settings)
    count, blocks, faces, bodies, peak = 0, 0, 0, 0, 0.0
    try:
        started = time.monotonic()
        while time.monotonic() - started < seconds:
            _, diagnostic = sensors.read()
            count += int(diagnostic['camera_open'])
            blocks += diagnostic['audio_blocks']
            faces = max(faces, diagnostic['visible_faces'] or 0)
            bodies = max(bodies, diagnostic.get('visible_bodies', 0))
            peak = max(peak, diagnostic['rms'] or 0)
            time.sleep(settings.camera_interval_seconds)
        return {'type': 'device_check', 'camera_frames': count, 'microphone_blocks': blocks,
                'max_visible_faces': faces, 'max_visible_bodies': bodies, 'peak_rms': peak,
                'visual_backend': sensors.visual.backend, 'semantic_models': sensors.semantic_status,
                'microphone_sample_rate': sensors.sample_rate, 'raw_data_saved': False,
                'cloud_audio_sent': False, 'passed': count > 0 and blocks > 0}
    finally:
        sensors.close()


def run_laptop(args: Any) -> None:
    """한 명령으로 실제 입력→규칙→질문→음성 응답→알림→SQLite를 연결한다.

    --trial-reminder는 명시적으로 선택한 실장치 시험용 기억이다. 실제 기억이라고
    표시하지 않고 별도 DB를 사용한다. 기본 실행은 기존 원격 장기기억을 사용한다.
    """
    enable_device_dependencies()
    settings = LaptopSettings.from_json(args.laptop_settings)
    if args.check_speaker:
        import numpy as np
        from .laptop_voice import play_pcm
        signal = (.05 * np.sin(2 * np.pi * 440 * np.arange(7200) / 24000) * 32767).astype('<i2').tobytes()
        print_event({'type': 'speaker_check', 'passed': play_pcm(signal, settings.speaker_index, threading.Event()),
                     'cloud_audio_sent': False})
        return
    if args.devices:
        import sounddevice as sd
        from proactive.app.hardware import DesktopHardwareBackend
        result = DesktopHardwareBackend().list_devices()
        result['speakers'] = [{'index': index, 'name': item['name']} for index, item in enumerate(sd.query_devices())
                              if item['max_output_channels'] > 0]
        result['default_speaker'] = int(sd.default.device[1])
        print_event(result)
        return
    if args.check_devices:
        result = check_devices(settings)
        print_event(result)
        if not result['passed']:
            raise RuntimeError('장치 표본을 얻지 못했습니다.')
        return

    from config import API_KEY, DEFAULT_USER_ID
    from .laptop_sensors import LaptopSensors
    from .laptop_voice import LaptopVoice
    if not API_KEY:
        raise RuntimeError('기존 mindmate/.env의 OPENAI_API_KEY가 필요합니다.')
    if args.trial_reminder:
        memory = MockMemoryAdapter([{'memory_id': 'laptop-trial', 'memory_type': 'task',
            'content': '노트북 연결 시험 확인 작업 미완료', 'created_at': datetime.now(timezone.utc).isoformat()}])
        db_path = args.db or 'runtime/laptop-trial.sqlite3'
    elif args.memory_file:
        facts = json.loads(Path(args.memory_file).read_text(encoding='utf-8-sig'))
        if not isinstance(facts, list) or not all(isinstance(fact, dict) for fact in facts):
            raise ValueError('memory-file에는 기억 객체 목록이 필요합니다.')
        memory = MockMemoryAdapter(facts)
        db_path = args.db or 'runtime/laptop-file.sqlite3'
    else:
        memory = RemoteMemoryAdapter.from_mindmate(args.user_id or DEFAULT_USER_ID)
        db_path = args.db or 'runtime/agent.sqlite3'

    # 장치 설정의 기존 RMS 임계값을 규칙/Feature에도 똑같이 사용한다.
    # 노트북은 실제 RMS를 제공하므로 누락 시 YES로 추정하지 않는다.
    agent_settings = replace(Settings.from_json(args.settings), sound_block_rms=settings.sound_block_rms,
                             require_sound_features=True, require_motion_features=True)
    store = SQLiteStore(local_path(db_path))
    voice = LaptopVoice(settings, print_event)
    sensors, decision_worker, preview = None, None, None
    stopped = threading.Event()
    try:
        agent = ProactiveAgent(memory, RealtimeOutputAdapter(voice.send_event, voice.is_ready),
                               store, SystemClock(), agent_settings)
        runtime = ProactiveRuntime(agent, lambda error: print_event({'type': 'decision_error', 'error': error}))
        voice.runtime = runtime
        # 장치를 먼저 검사한다. 카메라가 열리지 않는 상태에서 음성 연결을 사용하지 않는다.
        sensors = LaptopSensors(settings)
        agent.sensor_profile = {'profile_version': 'laptop-pose-v4' if agent_settings.pose_context_enabled else 'laptop-body-v3',
            'person_count': 'max(body_count, face_count) lower bound', 'camera': sensors.visual.backend + ' + Haar face',
            'speech_activity': 'Realtime server VAD only',
            'semantic_models': sensors.semantic_status,
            'sound_rms': 'independent RMS of normalized mono float32 microphone blocks',
            'motion_score': 'min(1, mean absolute grayscale difference / 255 / elapsed seconds), 320x240, gap<=3s',
            'microphone_sample_rate': sensors.sample_rate,
            'device_settings': {field.name: getattr(settings, field.name) for field in fields(settings)}}
        voice.connect()
        if args.preview or args.dashboard:
            from .dashboard import ProactiveDashboard
            preview = ProactiveDashboard(local_path(db_path), live=True, threshold=settings.sound_block_rms,
                on_permission=lambda probe_id, label, at: jsonable(agent.handle_permission(probe_id, label,
                    responded_at=at, response_id='button:'+uuid4().hex, response_method='BUTTON')),
                on_close=lambda: (stopped.set(), voice.stop.set()))
        print_event({'type': 'laptop_started', 'memory_source': 'explicit_trial' if args.trial_reminder else
                     'file' if args.memory_file else 'mindmate_remote', 'database': str(local_path(db_path)),
                     'raw_recording': False, 'audio_processing': 'OpenAI Realtime',
                     'stop': 'Ctrl+C', 'rule': '얼굴 양성 + 최신 음성 + 충분한 무음 + 기억 후보'})
        decision_worker = threading.Thread(target=runtime.run, args=(stopped,), name='ProactiveDecisionLoop')
        decision_worker.start()
        started, last_status = time.monotonic(), 0.0
        while (not voice.stop.is_set() and not (preview and preview.closed)
               and (not args.duration or time.monotonic() - started < args.duration)):
            snapshots, diagnostic = sensors.read(voice)
            for snapshot in snapshots:
                agent.ingest(snapshot)
            if preview or time.monotonic() - last_status >= 5:
                with agent._lock:
                    feature = agent.extractor.extract(agent.context)
                    prediction = agent.predictor.predict(feature)
                    active = agent.permission.active()
                    policy = dict(agent._policy_metadata)
                if preview:
                    preview.update(sensors.preview_frame, feature, prediction, memory_error=agent.last_memory_error,
                                   probe_state=active['state'] if active else None, policy=policy)
            if time.monotonic() - last_status >= 5:
                print_event({'type': 'context', 'visible_faces': diagnostic['visible_faces'],
                    'person_present': feature.person_present, 'speech_active': feature.speech_active_now,
                    'sound_rms': feature.sound_rms_now, 'sound_dbfs': feature.sound_dbfs_now,
                    'loud_sound': feature.loud_sound_now, 'speech_ratio': feature.speech_ratio_60s,
                    'loud_sound_ratio': feature.loud_sound_ratio_60s,
                    'silence_seconds': feature.silence_duration_sec, 'prediction': prediction.value.value,
                    'reason': prediction.reason, 'memory_error': agent.last_memory_error})
                last_status = time.monotonic()
            stopped.wait(settings.camera_interval_seconds)
        if voice.last_error:
            raise RuntimeError(f'음성 연결 중단: {voice.last_error}')
    finally:
        stopped.set()
        try:
            voice.close()
        finally:
            try:
                try:
                    if preview:
                        preview.close()
                finally:
                    if sensors:
                        sensors.close()
            finally:
                if decision_worker:
                    decision_worker.join()
                print_event({'type': 'laptop_stopped', 'metrics': agent.logger.metrics()} if 'agent' in locals()
                            else {'type': 'laptop_stopped'})
                store.close()
