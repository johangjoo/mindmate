"""프레임 수에 의존하지 않는 주시 누적과 재출력 정책. 외부 라이브러리 불필요."""

from dataclasses import dataclass, field


@dataclass
class GazeSample:
    captured_at: float
    target_id: int | None = None
    valid: bool = False
    looking: bool = False
    quality: str = "no_face"
    features: dict = field(default_factory=dict)
    target: list[float] | None = None


class AttentionPolicy:
    def __init__(self, settings: dict, max_age: float):
        self.settings = settings
        self.max_age = max_age
        self.target_id = None
        self.accumulated = 0.0
        self.state = "absent"
        self.reason = "no_face"
        self.last_emitted = float("-inf")
        self.latched = False
        self.previous_time = None
        self.previous_positive = False
        self.gap_since = None
        self.away_since = None

    def reset_dwell(self):
        self.accumulated = 0.0
        self.previous_positive = False

    def update(self, sample: GazeSample, now: float, *, blocked: str = "") -> bool:
        """새로운 유효 프레임의 연속 긍정 구간만 더하며, 출력할 때만 True."""
        fresh = 0 <= now - sample.captured_at <= self.max_age
        if blocked or not fresh:
            self.reset_dwell()
            self.previous_time = None
            self.state, self.reason = "blocked", blocked or "stale_frame"
            return False
        if self.previous_time is not None and sample.captured_at <= self.previous_time:
            return False
        delta = 0.0 if self.previous_time is None else sample.captured_at - self.previous_time
        self.previous_time = sample.captured_at
        if sample.target_id is not None and sample.target_id != self.target_id:
            self.target_id = sample.target_id
            self.reset_dwell()
            self.latched = False
            self.gap_since = self.away_since = None
            delta = 0.0
        if delta > self.settings["max_sample_interval"]:
            self.reset_dwell()

        positive = sample.valid and sample.looking and sample.target_id is not None
        if not positive:
            self.previous_positive = False
            self.gap_since = sample.captured_at if self.gap_since is None else self.gap_since
            # 유효한 시선 이탈 또는 명확한 얼굴 부재만 재출력을 허용한다.
            away = (sample.valid and not sample.looking) or sample.quality == "no_face"
            if away:
                self.away_since = sample.captured_at if self.away_since is None else self.away_since
                if sample.captured_at - self.away_since >= self.settings["away_seconds"]:
                    self.latched = False
                    self.reset_dwell()
            else:
                self.away_since = None
            if sample.captured_at - self.gap_since > self.settings["missing_grace"]:
                self.reset_dwell()
            self.state = "absent" if sample.quality == "no_face" else "tracking"
            self.reason = sample.quality if not sample.valid else "looking_away"
            return False

        if self.gap_since is not None and sample.captured_at - self.gap_since > self.settings["missing_grace"]:
            self.reset_dwell()
        self.gap_since = self.away_since = None
        if self.latched:
            self.state, self.reason = "cooldown", "already_emitted_this_contact"
            return False
        if now - self.last_emitted < self.settings["cooldown_seconds"]:
            self.reset_dwell()
            self.state, self.reason = "cooldown", "minimum_interval"
            return False
        if self.previous_positive and delta <= self.settings["max_sample_interval"]:
            self.accumulated += delta
        self.previous_positive = True
        self.state, self.reason = "candidate", "face_direction_and_iris"
        if self.accumulated + 1e-9 < self.settings["dwell_seconds"]:
            return False
        self.latched = True
        self.last_emitted = now
        self.state, self.reason = "established", "fresh_sustained_attention"
        return True

    def snapshot(self):
        return {"state": self.state, "reason": self.reason, "dwell_seconds": round(self.accumulated, 3)}
