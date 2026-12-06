"""공통 데이터 계약. None은 미관측이며 False/0과 의미가 다르다."""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
import math
from typing import Any

from .clock import utc


class CandidateStatus(str, Enum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class PredictionValue(str, Enum):
    YES = "YES"
    NO = "NO"
    UNKNOWN = "UNKNOWN"


class DecisionAction(str, Enum):
    ASK_PERMISSION = "ASK_PERMISSION"
    INTERVENE = "INTERVENE"
    WAIT = "WAIT"
    IGNORE = "IGNORE"


class DeliveryStatus(str, Enum):
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    SENDING = "SENDING"
    ACCEPTED = "ACCEPTED"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class OutputKind(str, Enum):
    """질문 재생 성공과 실제 알림 전달 성공을 혼동하지 않기 위한 종류."""
    PERMISSION = "PERMISSION"
    NOTIFICATION = "NOTIFICATION"
    DIRECT = "DIRECT"
    DIALOGUE = "DIALOGUE"


class PermissionState(str, Enum):
    REQUESTED = "REQUESTED"
    AWAITING_RESPONSE = "AWAITING_RESPONSE"
    GRANTED = "GRANTED"
    NOTIFICATION_PENDING = "NOTIFICATION_PENDING"
    UNRESOLVED = "UNRESOLVED"
    DENIED = "DENIED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"
    CONSUMED = "CONSUMED"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class PermissionResponse:
    """accepted는 해당 질문에 유효하게 연결했는지, label은 사용자의 허용 응답이다."""
    probe_id: str
    accepted: bool
    label: PredictionValue
    reason: str


@dataclass(frozen=True, slots=True)
class InterventionCandidate:
    candidate_id: str
    source_memory_id: str
    intervention_content: str
    reason: str
    priority: int
    created_at: datetime
    eligible_at: datetime
    expires_at: datetime
    dedup_key: str
    status: CandidateStatus = CandidateStatus.PENDING
    context_kind: str = 'task'
    deadline_at: str | None = None


@dataclass(frozen=True, slots=True)
class SensorSnapshot:
    """한 시각의 경량 관측. motion_score는 Adapter가 정규화한 0..1 변화량.

    누락된 필드는 해당 채널의 관측 시각을 갱신하지 않는다. 중단을 명시하려면
    camera_available/audio_available=False를 보낸다. confidence는 제공한 채널에
    적용하며 채널별 confidence가 있으면 이를 우선 사용한다.
    """
    timestamp: datetime
    person_count: int | None = None
    motion_score: float | None = None
    speech_activity: bool | None = None
    activity_state: str | None = None
    confidence: float | None = None
    camera_confidence: float | None = None
    audio_confidence: float | None = None
    camera_available: bool | None = None
    audio_available: bool | None = None
    sound_rms: float | None = None
    objects: tuple[str, ...] | None = None
    posture: str | None = None
    sound_kind: str | None = None
    presence_source: str | None = None
    sound_event: str | None = None
    sound_event_score: float | None = None
    upper_body_motion: float | None = None
    pose_observed: bool | None = None
    observed_activity_duration_sec: float | None = None

    def __post_init__(self) -> None:
        utc(self.timestamp)
        value = self.observed_activity_duration_sec
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError("활동 지속시간은 음수가 아닌 유한한 수여야 합니다.")
        if self.objects is not None and (not isinstance(self.objects, tuple) or not all(isinstance(x, str) and x for x in self.objects)):
            raise ValueError("objects는 문자열 tuple 또는 None이어야 합니다.")
        for name in ('posture', 'sound_kind', 'presence_source', 'sound_event'):
            if getattr(self, name) is not None and (not isinstance(getattr(self, name), str) or not getattr(self, name).strip()):
                raise ValueError(f"{name}은 문자열 또는 None이어야 합니다.")
        if self.person_count is not None and (type(self.person_count) is not int or self.person_count < 0):
            raise ValueError("person_count는 음수가 아닌 정수 또는 None이어야 합니다.")
        for name in ("speech_activity", "camera_available", "audio_available", "pose_observed"):
            value = getattr(self, name)
            if value is not None and type(value) is not bool:
                raise ValueError(f"{name}는 bool 또는 None이어야 합니다.")
        for name in ("motion_score", "confidence", "camera_confidence", "audio_confidence", "sound_rms", "sound_event_score", "upper_body_motion"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (float, int))
                                      or not math.isfinite(value) or not 0 <= value <= 1):
                raise ValueError(f"{name}는 0..1 범위의 유한한 수 또는 None이어야 합니다.")
        if self.activity_state is not None and (not isinstance(self.activity_state, str) or not self.activity_state.strip()):
            raise ValueError("activity_state는 비어 있지 않은 문자열 또는 None이어야 합니다.")


@dataclass(frozen=True, slots=True)
class InterruptibilityFeatures:
    """ML 모델에도 동일하게 전달할 Feature 계약. 무음은 관측된 구간만 계산한다."""
    timestamp: datetime
    feature_schema_version: str = "2.0"
    analysis_window_seconds: float = 60.0
    person_present: bool | None = None
    person_count: int | None = None
    speech_active_now: bool | None = None
    speech_ratio_60s: float | None = None
    silence_duration_sec: float | None = None
    mean_motion_60s: float | None = None
    motion_change: float | None = None
    inactivity_seconds: float | None = None
    activity_state: str | None = None
    activity_transition: str | None = None
    time_since_transition_sec: float | None = None
    presence_transition: str | None = None
    time_since_presence_transition_sec: float | None = None
    camera_data_age_sec: float | None = None
    audio_data_age_sec: float | None = None
    camera_window_coverage: float = 0.0
    audio_window_coverage: float = 0.0
    feature_validity: dict[str, bool] = field(default_factory=dict)
    # 2.0에서는 speech는 VAD만 뜻하고 소리 크기를 독립적으로 보존한다.
    sound_rms_now: float | None = None
    sound_dbfs_now: float | None = None
    mean_sound_rms_60s: float | None = None
    loud_sound_now: bool | None = None
    loud_sound_ratio_60s: float | None = None
    quiet_sound_duration_sec: float | None = None
    sound_data_age_sec: float | None = None
    sound_window_coverage: float = 0.0
    motion_now: float | None = None
    motion_data_age_sec: float | None = None
    objects: tuple[str, ...] | None = None
    posture: str | None = None
    sound_kind: str | None = None
    presence_source: str | None = None
    sound_event: str | None = None
    sound_event_score: float | None = None
    upper_body_motion: float | None = None
    pose_observed: bool | None = None
    sound_event_age_sec: float | None = None
    pose_data_age_sec: float | None = None
    posture_transition: str | None = None
    time_since_posture_transition_sec: float | None = None
    activity_duration_sec: float | None = None


@dataclass(frozen=True, slots=True)
class Prediction:
    value: PredictionValue
    reason: str


@dataclass(frozen=True, slots=True)
class InterventionMessage:
    candidate_id: str
    content: str
    reason: str
    priority: int
    timestamp: datetime
    decision_id: str
    kind: OutputKind = OutputKind.NOTIFICATION
    output_id: str = ""
    probe_id: str | None = None


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    status: DeliveryStatus
    detail: str = ""


@dataclass(frozen=True, slots=True)
class DecisionResult:
    decision_id: str
    action: DecisionAction
    candidate_id: str | None
    prediction: Prediction
    reason: str
    delivery_status: DeliveryStatus = DeliveryStatus.NOT_ATTEMPTED
    probe_id: str | None = None
    output_id: str | None = None


def jsonable(value: Any) -> Any:
    """공통 계약을 JSON으로 바꾸되 미관측 값은 null 그대로 보존한다."""
    if hasattr(value, "__dataclass_fields__"):
        return jsonable(asdict(value))
    if isinstance(value, datetime):
        return utc(value).isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    return value
