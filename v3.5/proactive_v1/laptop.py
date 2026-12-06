"""V3.5 카메라·마이크·스피커 설정 및 로컬 장치 점검."""
from dataclasses import dataclass, fields
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

from .runtime import ROOT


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
