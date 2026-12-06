"""Feature와 정책 임계값. 센서 주기에 맞춰 Settings를 교체할 수 있다."""

from dataclasses import dataclass, fields
import json
import math
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    window_seconds: float = 60.0
    retention_seconds: float = 120.0
    max_history: int = 4096
    sensor_max_age_seconds: float = 10.0
    max_sample_gap_seconds: float = 5.0
    min_window_coverage: float = 0.5
    min_confidence: float = 0.5
    inactivity_motion_threshold: float = 0.05
    quiet_seconds: float = 5.0
    sustained_speech_ratio: float = 0.4
    quiet_speech_ratio: float = 0.1
    sound_block_rms: float = 0.015
    quiet_loud_sound_ratio: float = 0.1
    sustained_loud_sound_ratio: float = 0.4
    require_sound_features: bool = False
    require_motion_features: bool = False
    pose_context_enabled: bool = False
    upper_body_still_threshold: float = .08
    upper_body_block_threshold: float = .5
    pose_transition_settle_seconds: float = 2.0
    motion_min_threshold: float = 0.0
    motion_block_threshold: float = 0.15
    motion_change_threshold: float = 0.08
    fallback_silence_seconds: float = 20.0
    transition_max_age_seconds: float = 30.0
    cooldown_seconds: float = 300.0
    permission_timeout_seconds: float = 15.0
    transcription_grace_seconds: float = 15.0
    permission_grant_seconds: float = 30.0
    decline_retry_seconds: float = 600.0
    unanswered_retry_seconds: float = 300.0
    output_ack_timeout_seconds: float = 30.0
    tick_interval_seconds: float = 1.0
    question_text: str = "지금 잠깐 이야기해도 괜찮을까요?"
    record_response_text: bool = False
    retry_seconds: float = 30.0
    memory_refresh_seconds: float = 300.0
    reminder_lead_seconds: float = 86400.0
    undated_task_lifetime_seconds: float = 7 * 86400.0
    work_states: tuple[str, ...] = ("work", "desk_work", "working")
    rest_states: tuple[str, ...] = ("break", "rest", "idle")

    def __post_init__(self) -> None:
        positive = ("window_seconds", "retention_seconds", "sensor_max_age_seconds",
                    "max_sample_gap_seconds", "pose_transition_settle_seconds", "quiet_seconds", "fallback_silence_seconds",
                    "transition_max_age_seconds", "retry_seconds", "memory_refresh_seconds",
                    "undated_task_lifetime_seconds", "permission_timeout_seconds", "permission_grant_seconds", "transcription_grace_seconds",
                    "decline_retry_seconds", "unanswered_retry_seconds", "output_ack_timeout_seconds", "tick_interval_seconds")
        for name in positive + ("cooldown_seconds", "reminder_lead_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name}은 유한한 수여야 합니다.")
            if value < 0 or (name in positive and value == 0):
                raise ValueError(f"{name}의 시간 범위가 올바르지 않습니다.")
        for name in ("min_window_coverage", "min_confidence", "inactivity_motion_threshold",
                     "sustained_speech_ratio", "quiet_speech_ratio", "sound_block_rms",
                     "quiet_loud_sound_ratio", "sustained_loud_sound_ratio", "upper_body_still_threshold", "upper_body_block_threshold", "motion_min_threshold", "motion_block_threshold", "motion_change_threshold"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 1:
                raise ValueError(f"{name}은 0..1 범위여야 합니다.")
        if self.sound_block_rms == 0:
            raise ValueError("sound_block_rms는 0보다 커야 합니다.")
        if type(self.pose_context_enabled) is not bool:
            raise ValueError("pose_context_enabled는 bool이어야 합니다.")
        if type(self.require_sound_features) is not bool:
            raise ValueError("require_sound_features는 bool이어야 합니다.")
        if type(self.require_motion_features) is not bool:
            raise ValueError("require_motion_features는 bool이어야 합니다.")
        if not self.motion_min_threshold < self.motion_block_threshold:
            raise ValueError('움직임 하한은 상한보다 작아야 합니다.')
        if type(self.max_history) is not int or self.max_history <= 0:
            raise ValueError("max_history는 양의 정수여야 합니다.")
        if self.retention_seconds < self.window_seconds + self.max_sample_gap_seconds:
            raise ValueError("기록 보존 구간은 분석 구간과 최대 관측 간격보다 길어야 합니다.")
        if not isinstance(self.question_text, str) or not self.question_text.strip():
            raise ValueError("허용 질문 문구가 필요합니다.")
        if type(self.record_response_text) is not bool:
            raise ValueError("record_response_text는 bool이어야 합니다.")
        for name in ("work_states", "rest_states"):
            values = getattr(self, name)
            if not isinstance(values, tuple) or not values or not all(isinstance(v, str) and v.strip() for v in values):
                raise ValueError(f"{name}은 비어 있지 않은 문자열 tuple이어야 합니다.")

    @classmethod
    def from_json(cls, path: str | Path) -> "Settings":
        """사용자가 JSON의 필요한 설정만 바꾼다. 오타/알 수 없는 키는 조용히 무시하지 않는다."""
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or set(data) - {field.name for field in fields(cls)}:
            raise ValueError("설정은 정의된 키만 포함하는 JSON 객체여야 합니다.")
        for key in ("work_states", "rest_states"):
            if key in data and isinstance(data[key], list):
                data[key] = tuple(data[key])
        return cls(**data)
