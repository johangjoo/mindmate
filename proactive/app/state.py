from __future__ import annotations

"""프레임 하나로 판단할 수 없는 시간적 맥락을 보관합니다."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from .models import Event, Observation


@dataclass
class TemporalState:
    """최근 관찰·사건과 현재 활동을 보관하는 제한 크기 메모리.

    deque의 maxlen 덕분에 장시간 실행해도 메모리가 계속 증가하지 않습니다.
    video_fps를 크게 바꾸면 같은 보존 시간에 맞춰 maxlen도 조정할 수 있습니다.
    """
    person_present: bool = False
    person_count: int = 0
    posture: str = "unknown"
    activity: str = "idle"
    activity_started_at: datetime | None = None
    last_seen_at: datetime | None = None
    last_intervention_at: datetime | None = None
    last_intervention_key: str | None = None
    intervention_times: dict[str, datetime] = field(default_factory=dict)
    activity_question_asked: bool = False
    observations: deque[Observation] = field(default_factory=lambda: deque(maxlen=600))
    recent_events: deque[Event] = field(default_factory=lambda: deque(maxlen=100))

    def duration(self, now: datetime) -> float:
        """현재 activity가 시작된 뒤 지난 시간을 초 단위로 반환합니다."""
        return 0.0 if self.activity_started_at is None else max(0.0, (now - self.activity_started_at).total_seconds())

    def recent_ratio(self, field_name: str, seconds: float, now: datetime, *, audio: bool = True) -> float:
        """지정된 최근 구간에서 관찰 필드의 평균을 계산합니다.

        audio=False이면 VisualObservation에서 필드를 찾습니다. 새 확률 필드를
        추가할 때 이름이 모델 dataclass와 정확히 일치해야 합니다.
        """
        values: list[float] = []
        for observation in reversed(self.observations):
            if (now - observation.timestamp).total_seconds() > seconds:
                break
            target = observation.audio if audio else observation.visual
            values.append(float(getattr(target, field_name)))
        return sum(values) / len(values) if values else 0.0

    def important_event_age(self, kind: str, now: datetime) -> float | None:
        """가장 최근의 특정 사건이 몇 초 전에 발생했는지 찾습니다."""
        for event in reversed(self.recent_events):
            if event.kind == kind:
                return max(0.0, (now - event.timestamp).total_seconds())
        return None
