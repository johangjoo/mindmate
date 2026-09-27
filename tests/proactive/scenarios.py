from __future__ import annotations

"""실제 카메라·마이크 없이 전체 판단 흐름을 재현하는 고정 시나리오."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.models import AudioObservation, Observation, VisualObservation


@dataclass(frozen=True)
class Scenario:
    """사람이 읽을 설명과 시간순 Observation 목록."""
    name: str
    description: str
    observations: list[Observation]


def _observation(at: datetime, *, people: int = 1, posture: str = "sitting", motion: float = 0.12, head: float = 0.1,
                 desk: bool = True, objects: list[str] | None = None, drop: float = 0.0, voice: float = 0.0,
                 conversation: float = 0.0, keyboard: float = 0.0, impact: float = 0.0, sigh: float = 0.0,
                 humming: float = 0.0, tapping: float = 0.0) -> Observation:
    """테스트용 Observation을 짧게 생성하는 내부 도우미."""
    return Observation(
        timestamp=at,
        visual=VisualObservation(people, posture, motion, head, desk, objects or ["laptop"], drop, 0.9),
        audio=AudioObservation(voice=voice, conversation=conversation, keyboard=keyboard, impact=impact, sigh=sigh,
                               humming=humming, repetitive_tapping=tapping, energy=max(voice, keyboard, impact)),
        source="simulation",
        device_status={"camera": "simulated", "microphone": "simulated"},
    )


def build_scenario(name: str, start: datetime | None = None, *, long_seconds: float = 3.0) -> Scenario:
    """이름에 해당하는 재현 가능한 관찰 시퀀스를 생성합니다."""
    start = start or datetime.now().replace(microsecond=0)
    if name == "arrival":
        frames = [_observation(start, people=0, posture="unknown", desk=False, objects=[]), _observation(start + timedelta(seconds=2), people=1)]
        return Scenario(name, "빈 공간에 사용자가 등장", frames)
    if name == "long_work":
        frames = [_observation(start, keyboard=0.8), _observation(start + timedelta(seconds=long_seconds + 1), keyboard=0.8)]
        return Scenario(name, "책상 작업이 임계시간 이상 지속", frames)
    if name == "conversation":
        frames = [_observation(start + timedelta(seconds=i), people=2, voice=0.9, conversation=0.9, desk=False) for i in range(14)]
        return Scenario(name, "두 사람이 대화 중이어서 개입 금지", frames)
    if name == "fatigue":
        frames = [
            _observation(start),
            _observation(start + timedelta(seconds=1), sigh=0.70),
        ]
        return Scenario(name, "한숨 후보음 한 번 감지", frames)
    if name == "music":
        frames = [_observation(start, desk=False, humming=0.8, tapping=0.8), _observation(start + timedelta(seconds=4), desk=False, humming=0.8, tapping=0.8)]
        return Scenario(name, "흥얼거림과 반복 타격 지속", frames)
    if name == "accident":
        frames = [
            _observation(start, posture="standing", desk=False, motion=0.3),
            _observation(start + timedelta(seconds=1), posture="lying", desk=False, motion=0.05, drop=0.9, impact=0.95),
            _observation(start + timedelta(seconds=9), posture="lying", desk=False, motion=0.02),
        ]
        return Scenario(name, "충격음과 몸 위치 급락 뒤 움직임 없음", frames)
    if name == "loud_impact":
        frames = [_observation(start, desk=False, motion=0.2, impact=0.90)]
        return Scenario(name, "매우 높은 충격음 확률로 즉시 안전 확인", frames)
    if name == "dropped_object":
        frames = [_observation(start, motion=0.3), _observation(start + timedelta(seconds=1), motion=0.4, impact=0.95)]
        return Scenario(name, "물체만 떨어진 위험 오탐 방지", frames)
    raise ValueError(f"알 수 없는 시나리오: {name}")
