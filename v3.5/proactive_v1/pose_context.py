"""관절의 관측 변화만 요약한다. 공부/집중/휴식 같은 의도는 추정하지 않는다."""

import math
from datetime import datetime
from typing import Any


class PoseContext:
    """어깨 폭 기준 이동 속도와 일정 시간 유지된 상태. 원본/무한 history는 저장하지 않는다."""

    def __init__(self, *, gap_seconds: float = 2, dwell_seconds: float = 2,
                 still_threshold: float = .08, active_threshold: float = .18) -> None:
        self.gap, self.dwell = gap_seconds, dwell_seconds
        self.still, self.active = still_threshold, active_threshold
        self.reset()

    def reset(self) -> None:
        self.previous = None
        self.states: dict[str, tuple[str, datetime]] = {}
        self.pending: dict[str, tuple[str, datetime]] = {}

    def _stable(self, name: str, value: str | None, at: datetime) -> str | None:
        if value is None:
            self.states.pop(name, None)
            self.pending.pop(name, None)
            return None
        if self.pending.get(name, (None,))[0] != value:
            self.pending[name] = (value, at)
        if (at - self.pending[name][1]).total_seconds() >= self.dwell:
            if self.states.get(name, (None,))[0] != value:
                self.states[name] = (value, at)
        return self.states.get(name, (None,))[0]

    def observe(self, points: Any, at: datetime, *, aspect: float = 4/3,
                person_count: int | None = 1, posture: str | None = None) -> dict[str, Any]:
        """같은 관절 집합의 초당 이동/어깨폭을 0..1로 제한한다. 가림·다중 사람·공백은 초기화한다."""
        ids = (11, 12, 13, 14, 15, 16)
        empty = dict(pose_observed=True, upper_body_motion=None, observed_activity_duration_sec=None, activity_state='unknown', posture='unknown')
        if (person_count != 1 or not points or len(points) <= 16 or
                any((points[i].visibility or 0) < .6 for i in ids)):
            self.reset()
            return empty
        coords = tuple((points[i].x * aspect, points[i].y) for i in ids)
        width = math.dist(coords[0], coords[1])
        if width < .05 or not all(math.isfinite(v) for point in coords for v in point):
            self.reset()
            return empty
        motion = None
        if self.previous:
            prev_at, prev_coords, prev_width = self.previous
            dt = (at - prev_at).total_seconds()
            if not 0 < dt <= self.gap:
                self.reset()
            else:
                motion = min(1., sum(math.dist(a, b) for a, b in zip(coords, prev_coords)) / len(ids)
                             / ((width + prev_width) / 2) / dt)
        self.previous = (at, coords, width)
        current = self.states.get('activity', (None,))[0]
        observed = ('upper_body_active' if motion >= self.active else 'upper_body_still' if motion <= self.still
                    else current) if motion is not None else None
        activity = self._stable('activity', observed, at)
        stable_posture = self._stable('posture', posture, at)
        duration = (at-self.states['activity'][1]).total_seconds() if activity else None
        return dict(pose_observed=True, upper_body_motion=motion, observed_activity_duration_sec=duration, activity_state=activity or 'unknown',
                    posture=stable_posture or 'unknown')
