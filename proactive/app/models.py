from __future__ import annotations

"""파이프라인 단계 사이에서 주고받는 데이터 형식.

새 센서나 판단 단계를 추가할 때는 임의의 dict를 넘기기보다 이 파일의
dataclass를 확장해야 각 단계의 입력과 출력이 명확하게 유지됩니다.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ActionType(str, Enum):
    """정책이 선택할 수 있는 행동의 강도와 전달 방식."""
    WAIT = "WAIT"
    OBSERVE = "OBSERVE"
    NONVERBAL = "NONVERBAL"
    ASK = "ASK"
    SPEAK = "SPEAK"
    TOOL = "TOOL"
    ALERT = "ALERT"


@dataclass(slots=True)
class VisualObservation:
    """한 비디오 프레임에서 추출한 시각 정보. 확률값은 0.0~1.0입니다."""
    person_count: int = 0
    posture: str = "unknown"
    motion: float = 0.0
    head_down: float = 0.0
    near_desk: bool = False
    objects: list[str] = field(default_factory=list)
    vertical_drop: float = 0.0
    confidence: float = 0.0


@dataclass(slots=True)
class AudioObservation:
    """최근 오디오 블록에서 추출한 소리별 확률과 전체 에너지."""
    voice: float = 0.0
    conversation: float = 0.0
    keyboard: float = 0.0
    door: float = 0.0
    footsteps: float = 0.0
    impact: float = 0.0
    sigh: float = 0.0
    laughter: float = 0.0
    music: float = 0.0
    humming: float = 0.0
    repetitive_tapping: float = 0.0
    energy: float = 0.0


@dataclass(slots=True)
class Observation:
    """동일 시점의 시각·음성 관찰을 묶은 파이프라인 입력."""
    timestamp: datetime
    visual: VisualObservation = field(default_factory=VisualObservation)
    audio: AudioObservation = field(default_factory=AudioObservation)
    source: str = "live"
    device_status: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Event:
    """연속 관찰 사이에서 발견한 의미 있는 변화."""
    kind: str
    timestamp: datetime
    confidence: float
    evidence: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Trigger:
    """개입 여부를 검토해야 하는 조건. Event보다 장기 맥락을 포함합니다."""
    kind: str
    confidence: float
    evidence: list[str]
    urgency: float = 0.0


@dataclass(slots=True)
class Situation:
    """여러 Trigger 중 가장 중요한 것을 사람이 이해할 수 있게 정리한 결과."""
    description: str
    evidence: list[str]
    confidence: float
    uncertainty: list[str]
    help_likelihood: float
    candidate_action: ActionType
    trigger_kind: str = "none"


@dataclass(slots=True)
class Decision:
    """최종 행동과 그 이유. utterance가 None이면 말로 출력하지 않습니다."""
    action: ActionType
    reason: str
    utterance: str | None = None


def jsonable(value: Any) -> Any:
    """JSON 로그에서 dataclass, Enum, 시간을 일관되게 표현한다."""
    if hasattr(value, "__dataclass_fields__"):
        return {key: jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    return value
