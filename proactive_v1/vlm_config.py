"""본 앱의 선택적 VLM 서비스 설정. 기존 센서/개인화 설정과 분리한다."""
from dataclasses import dataclass, fields
from datetime import time
import json
import math
from pathlib import Path


@dataclass(frozen=True, slots=True)
class VLMSettings:
    enabled: bool = False
    model_id: str = 'Qwen/Qwen3-VL-4B-Instruct'
    python_executable: str = 'experiments/activity_recognition/.venv/Scripts/python.exe'
    quantization: str = 'nf4'
    scene_mode: str = 'rest_evidence'
    camera_interval_seconds: float = 1.0
    inference_interval_seconds: float = 3.0
    frame_max_age_seconds: float = 2.0
    observation_max_age_seconds: float = 6.0
    window_seconds: float = 15.0
    sample_count: int = 5
    required_rest: int = 4
    minimum_span_seconds: float = 12.0
    max_sample_gap_seconds: float = 5.0
    inference_timeout_seconds: float = 60.0
    load_timeout_seconds: float = 600.0
    max_pixels: int = 196608
    max_new_tokens: int = 256
    dnd_start: str = ''
    dnd_end: str = ''
    timezone_offset_hours: float = 9.0
    conversation_hold_seconds: float = 15.0
    status_interval_seconds: float = 5.0
    database: str = 'runtime/vlm-agent.sqlite3'
    blocked_reference: str = 'experiments/activity_recognition/assets/camera_blocked_signature.json'

    def __post_init__(self) -> None:
        if self.scene_mode not in ('rest_evidence', 'household_rules'):
            raise ValueError('알 수 없는 단일 프레임 관측 모드입니다.')
        if type(self.enabled) is not bool:
            raise ValueError('enabled는 bool이어야 합니다.')
        for name in ('camera_interval_seconds', 'inference_interval_seconds', 'frame_max_age_seconds',
                     'observation_max_age_seconds', 'window_seconds', 'minimum_span_seconds',
                     'max_sample_gap_seconds', 'inference_timeout_seconds', 'load_timeout_seconds',
                     'conversation_hold_seconds', 'status_interval_seconds'):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name}은 양의 유한한 수여야 합니다.')
        for name in ('sample_count', 'required_rest', 'max_pixels', 'max_new_tokens'):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError(f'{name}은 양의 정수여야 합니다.')
        if self.sample_count < 2 or self.required_rest > self.sample_count or self.minimum_span_seconds > self.window_seconds:
            raise ValueError('관측 개수/시간 범위가 일관되지 않습니다.')
        if self.model_id != 'Qwen/Qwen3-VL-4B-Instruct' or self.quantization not in ('nf4', 'none'):
            raise ValueError('4B 모델과 nf4/none 양자화만 지원합니다.')
        if type(self.timezone_offset_hours) not in (int, float) or not -12 <= self.timezone_offset_hours <= 14:
            raise ValueError('시간대 범위가 올바르지 않습니다.')
        if bool(self.dnd_start) != bool(self.dnd_end):
            raise ValueError('방해 금지 시작과 종료를 함께 지정하세요.')
        for value in (self.dnd_start, self.dnd_end):
            if value:
                if not isinstance(value, str) or len(value) != 5:
                    raise ValueError('방해 금지 시각은 HH:MM 형식입니다.')
                time.fromisoformat(value)
        for name in ('python_executable', 'database'):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(f'{name} 경로가 필요합니다.')

    @classmethod
    def from_json(cls, path: str | Path) -> 'VLMSettings':
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or set(data) - {f.name for f in fields(cls)}:
            raise ValueError('VLM 설정에 알 수 없는 키가 있습니다.')
        return cls(**data)
