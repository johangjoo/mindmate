"""실제 시간을 기다리지 않고 동일한 로직을 검증할 수 있는 시계."""

from datetime import datetime, timedelta, timezone
from typing import Protocol


def utc(value: datetime) -> datetime:
    """시간대 없는 시각은 추측하지 않고 거부하며 UTC로 통일한다."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("시각에는 시간대가 필요합니다.")
    return value.astimezone(timezone.utc)


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        """운영 환경의 현재 UTC 시각을 반환한다."""
        return datetime.now(timezone.utc)


class FakeClock:
    """테스트와 데모에서만 사용하는 전진 가능한 가상 시계."""

    def __init__(self, now: datetime) -> None:
        self._now = utc(now)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        """가상 시간을 전진한다. 역행은 관측 순서를 깨므로 허용하지 않는다."""
        if seconds < 0:
            raise ValueError("시간을 역행할 수 없습니다.")
        self._now += timedelta(seconds=seconds)
