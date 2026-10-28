"""원본 영상 저장 없이 최신 유효 프레임 하나만 공유한다. 카메라를 직접 열지 않는다."""
from datetime import datetime
import threading
from typing import Any

from .clock import utc
from .frame_quality import QualityGuard
from .vlm_config import VLMSettings


class LatestFrame:
    def __init__(self, settings: VLMSettings, guard: QualityGuard) -> None:
        self.settings, self.guard = settings, guard
        self._lock = threading.Lock()
        self._latest: tuple[Any, datetime] | None = None
        self._last_at: datetime | None = None
        self.error: str | None = 'camera_starting'

    def publish(self, image: Any, captured_at: datetime) -> bool:
        with self._lock:
            captured_at = utc(captured_at)
            if self._last_at is not None and captured_at <= self._last_at:
                return False
            self._last_at = captured_at
            reasons = self.guard.check(image, captured_at.timestamp())
            self.error = ','.join(reasons) or None
            if reasons:
                self._latest = None
                return False
            self._latest = (image.copy(), captured_at)
            return True

    def latest(self, now: datetime) -> tuple[Any, datetime] | None:
        with self._lock:
            if self._latest is None or not 0 <= (utc(now)-self._latest[1]).total_seconds() <= self.settings.frame_max_age_seconds:
                return None
            return self._latest[0].copy(), self._latest[1]
