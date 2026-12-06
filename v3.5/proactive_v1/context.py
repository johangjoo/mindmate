"""인식 알고리즘을 포함하지 않는 Sensor Adapter 계약과 제한된 관측 기록."""

from collections import deque
from datetime import datetime, timedelta
from typing import Any, Iterable, Protocol

from .clock import Clock, utc
from .config import Settings
from .models import SensorSnapshot


class SensorAdapter(Protocol):
    def read(self) -> SensorSnapshot | None: ...


class MockSensorAdapter:
    """이미 생성한 관측을 순서대로 반환한다. 종료/중단은 None으로 표현한다."""

    def __init__(self, snapshots: Iterable[SensorSnapshot]) -> None:
        self._snapshots = iter(snapshots)

    def read(self) -> SensorSnapshot | None:
        return next(self._snapshots, None)


class ContextManager:
    """영상/음성 원본 없이 경량 Snapshot만 시간/개수 한도 안에서 보관한다.

    입력 시각은 공통 Clock과 같은 시간축이어야 한다. 미래 및 역순 입력은 거부하고
    직전 정상 상태를 보존한다. 동일 시각의 서로 다른 채널 입력은 허용한다.
    이 객체는 ProactiveAgent의 lock 안에서 사용하는 단일 작성자 계약이다.
    """

    def __init__(self, settings: Settings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock
        self._history: deque[SensorSnapshot] = deque(maxlen=settings.max_history)
        self._latest_timestamp: datetime | None = None
        self.last_error: str | None = None

    def ingest(self, value: SensorSnapshot | dict[str, Any]) -> bool:
        """형식 오류는 last_error로 보고하고 정상 기록에 섞지 않는다."""
        try:
            if isinstance(value, dict):
                data = dict(value)
                if isinstance(data.get('objects'), list):
                    data['objects'] = tuple(data['objects'])
                if isinstance(data.get("timestamp"), str):
                    data["timestamp"] = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
                value = SensorSnapshot(**data)
            if not isinstance(value, SensorSnapshot):
                raise ValueError("Snapshot 또는 정의된 필드의 dict가 필요합니다.")
            timestamp, now = utc(value.timestamp), utc(self.clock.now())
            if timestamp > now:
                raise ValueError("미래 관측은 현재 판단에 사용할 수 없습니다.")
            if self._latest_timestamp is not None and timestamp < self._latest_timestamp:
                raise ValueError("시간 순서가 역전된 관측입니다.")
            self._history.append(value)
            self._latest_timestamp = timestamp
            self._prune(now)
            self.last_error = None
            return True
        except (ValueError, TypeError, OverflowError) as exc:
            self.last_error = str(exc)
            return False

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(seconds=self.settings.retention_seconds)
        while self._history and utc(self._history[0].timestamp) < cutoff:
            self._history.popleft()

    def history(self) -> tuple[SensorSnapshot, ...]:
        """시간 경과만으로도 오래된 기록을 정리하고 읽기 전용 목록을 반환한다."""
        self._prune(utc(self.clock.now()))
        return tuple(self._history)
