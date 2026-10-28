"""관측 사실과 모델 해석을 따로 보존하며 휴식 근거를 시간적으로 누적한다."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime
import json
import threading

from .clock import utc
from .vlm_config import VLMSettings


@dataclass(frozen=True, slots=True)
class SceneObservation:
    timestamp: datetime
    scene: str
    visible_actions: tuple[str, ...]
    rest_evidence: tuple[str, ...]
    work_evidence: tuple[str, ...]
    rest_candidate: bool
    ambiguous: bool
    person_present: bool
    person_count: int

    @classmethod
    def parse(cls, raw: str, captured_at: datetime) -> 'SceneObservation':
        """JSON 형식 검사는 정확도 검증이 아니다. 모델이 쓴 시각은 신뢰하지 않는다."""
        if not isinstance(raw, str) or len(raw) > 16000:
            raise ValueError('VLM 응답 크기가 잘못되었습니다.')
        text = raw.strip()
        if text.startswith('```') and text.endswith('```'):
            text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError('상황 JSON 객체가 필요합니다.')
        values = {}
        for name in ('scene',):
            value = data.get(name)
            if not isinstance(value, str) or not value.strip() or len(value) > 1000:
                raise ValueError('짧은 상황 문장이 필요합니다.')
            values[name] = value.strip()
        for name in ('visible_actions', 'rest_evidence', 'work_evidence'):
            value = data.get(name)
            if (not isinstance(value, list) or len(value) > 12
                    or any(not isinstance(x, str) or not x.strip() or len(x) > 500 for x in value)):
                raise ValueError(f'{name}은 짧은 관측 문자열 목록이어야 합니다.')
            values[name] = tuple(x.strip() for x in value)
        for name in ('rest_candidate', 'ambiguous', 'person_present'):
            if type(data.get(name)) is not bool:
                raise ValueError(f'{name}은 bool이어야 합니다.')
            values[name] = data[name]
        count = data.get('person_count')
        if type(count) is not int or not 0 <= count <= 100 or bool(count) != values['person_present']:
            raise ValueError('사람 수와 존재 여부가 일치해야 합니다.')
        return cls(timestamp=utc(captured_at), person_count=count, **values)

    @property
    def positive_rest(self) -> bool:
        return (self.person_count == 1 and self.person_present and not self.ambiguous
                and self.rest_candidate and bool(self.rest_evidence) and bool(self.visible_actions)
                and not self.work_evidence)


class TemporalContext:
    """중복/미래/지연 관측은 누적하지 않는다. 작업 재개와 장애는 이전 후보를 끊는다."""

    def __init__(self, settings: VLMSettings) -> None:
        self.settings = settings
        self._history: deque[SceneObservation] = deque(maxlen=256)
        self._lock = threading.RLock()
        self._last_timestamp: datetime | None = None
        self._invalid_at: datetime | None = None
        self._error: str | None = '관측 준비 중'

    def invalidate(self, at: datetime, reason: str) -> None:
        with self._lock:
            at = utc(at)
            if self._invalid_at is None or at > self._invalid_at:
                self._invalid_at = at
            self._history.clear()
            self._error = reason

    def add(self, observation: SceneObservation, received_at: datetime) -> bool:
        with self._lock:
            at, now = utc(observation.timestamp), utc(received_at)
            if (not 0 <= (now-at).total_seconds() <= self.settings.observation_max_age_seconds
                    or self._last_timestamp is not None and at <= self._last_timestamp
                    or self._invalid_at is not None and at <= self._invalid_at):
                return False
            if (self._last_timestamp is not None
                    and (at-self._last_timestamp).total_seconds() > self.settings.max_sample_gap_seconds):
                self._history.clear()
            self._last_timestamp = at
            # 불명확 관측 하나는 4/5 정책에서 허용하지만 작업/부재/다중 인물은 세대를 끊는다.
            if observation.work_evidence or observation.person_count != 1:
                self._history.clear()
            self._history.append(observation)
            self._error = None
            return True

    def evaluate(self, now: datetime) -> dict:
        with self._lock:
            now, s = utc(now), self.settings
            recent = [o for o in self._history if 0 <= (now-o.timestamp).total_seconds() <= s.window_seconds][-s.sample_count:]
            latest = recent[-1] if recent else None
            span = (recent[-1].timestamp-recent[0].timestamp).total_seconds() if recent else 0
            positive = sum(o.positive_rest for o in recent)
            fresh = latest is not None and (now-latest.timestamp).total_seconds() <= s.observation_max_age_seconds
            enough = (fresh and latest.positive_rest and len(recent) == s.sample_count
                      and positive >= s.required_rest and span >= s.minimum_span_seconds
                      and not any(o.work_evidence for o in recent))
            return dict(rest_candidate=bool(enough), samples=len(recent), positive=positive, span_seconds=span,
                        scene=latest.scene if latest else None,
                        observation_at=latest.timestamp.isoformat() if latest else None,
                        reason=self._error or ('반복된 휴식 근거 확인' if enough else '최신 휴식 근거/관측 기간 부족'),
                        observation_timestamps=[o.timestamp.isoformat() for o in recent])
