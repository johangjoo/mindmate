"""Require sustained evidence and release before another STOP."""
import math


class StopGate:
    def __init__(self, hold_seconds=0.2, release_seconds=0.4, max_gap_seconds=0.2):
        self.hold_seconds = hold_seconds
        self.release_seconds = release_seconds
        self.max_gap_seconds = max_gap_seconds
        self.last_at = None
        self.started_at = None
        self.released_at = None
        self.latched = False

    def update(self, detected: bool, at: float) -> bool:
        if not math.isfinite(at) or self.last_at is not None and at <= self.last_at:
            return False
        if self.last_at is not None and at - self.last_at > self.max_gap_seconds:
            self.started_at = self.released_at = None
        self.last_at = at
        if not detected:
            self.started_at = None
            if self.released_at is None:
                self.released_at = at
            if at - self.released_at >= self.release_seconds:
                self.latched = False
            return False
        self.released_at = None
        if self.started_at is None:
            self.started_at = at
        if not self.latched and at - self.started_at >= self.hold_seconds:
            self.latched = True
            return True
        return False
