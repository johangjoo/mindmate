"""인체감지(PIR) 기반 Proactive 활성 상태. 센서 연결부와 발화 정책을 분리한다.

상태는 메모리에만 있다. 재시작하면 IDLE에서 시작하며 이전 감지를 현재 재실 근거로 쓰지 않는다.
시각은 단조 시계 초(time.monotonic)만 사용하므로 시스템 시각 변경의 영향을 받지 않는다.

- ACTIVE: PIR 신호가 현재 감지 중이다.
- GRACE: 감지가 끊겼지만 마지막 감지 후 hold_seconds 이내이거나, 그 뒤 카메라가 최근 사람을 확인했다.
- IDLE: 유지시간이 지난 뒤 absence_confirm_seconds 동안 카메라의 사람 확인이 없었다.

카메라의 단일 미검출은 부재로 확정하지 않는다. 카메라를 쓸 수 없으면 사람이 있다고 가정하지 않으므로
확인 기간이 지나면 IDLE이 된다. PIR 오류도 감지로 취급하지 않는다.
"""
from dataclasses import dataclass, fields
import json
import math
from pathlib import Path
import threading
import time
from typing import Callable, Protocol

IDLE, ACTIVE, GRACE = 'IDLE', 'ACTIVE', 'GRACE'


@dataclass(frozen=True, slots=True)
class PresenceSettings:
    enabled: bool = False
    hold_seconds: float = 600.0
    absence_confirm_seconds: float = 60.0
    poll_seconds: float = 0.2
    sensor_error_after: int = 5
    source: str = 'none'          # none | file | gpiozero
    path: str = ''                # file: 0/1을 쓰는 외부 감지 프로그램의 상태 파일
    pin: int | None = None        # gpiozero: 하드웨어 확정 후 명시해야 한다. 기본 핀을 가정하지 않는다.

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError('presence.enabled must be bool')
        for name in ('hold_seconds', 'absence_confirm_seconds', 'poll_seconds'):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'presence.{name} must be positive')
        if type(self.sensor_error_after) is not int or self.sensor_error_after < 1:
            raise ValueError('presence.sensor_error_after must be a positive integer')
        if self.source not in ('none', 'file', 'gpiozero'):
            raise ValueError('presence.source must be none, file or gpiozero')
        if self.source == 'file' and not self.path:
            raise ValueError('presence.path is required for the file source')
        if self.source == 'gpiozero' and (type(self.pin) is not int or self.pin < 0):
            raise ValueError('presence.pin must be set explicitly for gpiozero')

    @classmethod
    def from_dict(cls, data: dict) -> 'PresenceSettings':
        if not isinstance(data, dict) or set(data) - {f.name for f in fields(cls)}:
            raise ValueError('unknown presence setting')
        return cls(**data)


class PresenceSource(Protocol):
    def read(self) -> bool:
        """현재 감지 여부. 읽기 실패는 예외로 알린다(감지로 바꾸지 않는다)."""
        ...

    def close(self) -> None: ...


class FilePresenceSource:
    """외부 GPIO 도구가 '1'/'0'을 기록한 파일을 읽는다. 특정 센서/핀에 종속되지 않는다."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def read(self) -> bool:
        value = self.path.read_text(encoding='ascii').strip()
        if value not in ('0', '1'):
            raise ValueError('presence file must contain 0 or 1')
        return value == '1'

    def close(self) -> None:
        pass


class GPIOZeroPresenceSource:
    """Raspberry Pi OS의 gpiozero가 있을 때만 사용한다. 핀은 설정에서 명시해야 한다(미검증)."""

    def __init__(self, pin: int) -> None:
        from gpiozero import MotionSensor  # 지연 import: 개발 PC에는 필요 없다.
        self._sensor = MotionSensor(pin)

    def read(self) -> bool:
        return bool(self._sensor.motion_detected)

    def close(self) -> None:
        self._sensor.close()


def create_source(settings: PresenceSettings) -> PresenceSource | None:
    if settings.source == 'file':
        return FilePresenceSource(settings.path)
    if settings.source == 'gpiozero':
        return GPIOZeroPresenceSource(settings.pin)
    return None


class PresenceGate:
    """가상 입력(motion/camera/sensor_error)으로 전체 전환을 시험할 수 있는 순수 상태 머신."""

    def __init__(self, settings: PresenceSettings | None = None,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.settings = settings or PresenceSettings()
        self.monotonic = monotonic
        self._lock = threading.Lock()
        self._motion = False
        self._last_motion: float | None = None
        self._last_camera_person: float | None = None
        self._errors = 0
        self.sensor_error = False

    @property
    def enabled(self) -> bool:
        return self.settings.enabled

    def motion(self, detected: bool) -> None:
        """PIR 읽기 결과. 반복 True는 마지막 감지 시각만 갱신한다."""
        with self._lock:
            now = self.monotonic()
            self._errors = 0
            self.sensor_error = False
            self._motion = bool(detected)
            if detected:
                self._last_motion = now

    def sensor_failed(self) -> None:
        """연속 실패가 기준을 넘으면 감지 신호를 끊긴 것으로 본다. 재실을 가정하지 않는다."""
        with self._lock:
            self._errors += 1
            if self._errors >= self.settings.sensor_error_after:
                self.sensor_error = True
                self._motion = False

    def camera(self, person_count: int | None) -> None:
        """카메라 관측. 사람 확인만 유지 근거다. 미검출(None/0)은 별도로 기록하지 않는다."""
        if person_count is None or person_count < 1:
            return
        with self._lock:
            # IDLE에서는 카메라가 Proactive를 다시 켜지 않는다. 활성화는 PIR만 한다.
            if self._state(self.monotonic()) != IDLE:
                self._last_camera_person = self.monotonic()

    def _state(self, now: float) -> str:
        if not self.settings.enabled:
            return ACTIVE
        if self._motion and self._last_motion is not None:
            return ACTIVE
        if self._last_motion is None:
            return IDLE
        anchor = self._last_motion + self.settings.hold_seconds
        if now < anchor:
            return GRACE
        if self._last_camera_person is not None:
            anchor = max(anchor, self._last_camera_person)
        return GRACE if now < anchor + self.settings.absence_confirm_seconds else IDLE

    def state(self) -> str:
        with self._lock:
            state = self._state(self.monotonic())
            if state == IDLE:
                # IDLE이 된 뒤에는 이전 카메라 확인을 다음 활성 구간에 이어 쓰지 않는다.
                self._last_camera_person = None
            return state

    def active(self) -> bool:
        return self.state() != IDLE

    def snapshot(self) -> dict:
        state = self.state()
        with self._lock:
            now = self.monotonic()
            return dict(state=state, enabled=self.settings.enabled, motion=self._motion,
                        sensor_error=self.sensor_error,
                        seconds_since_motion=None if self._last_motion is None else now - self._last_motion,
                        seconds_since_camera_person=None if self._last_camera_person is None
                        else now - self._last_camera_person)


def load_operations(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or set(data) - {'presence', 'retention'}:
        raise ValueError('operations settings may only contain presence and retention')
    return data
