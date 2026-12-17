"""Pi scene candidates. Schedule, presence and playback remain host decisions."""
from collections import deque

from proactive.ysi_score import THRESHOLDS, evaluate


FREQUENCIES = {'high': 1, 'medium': 2, 'low': 3}


class _ScenePolicy:
    def __init__(self, frequency='high'):
        if frequency not in FREQUENCIES:
            raise ValueError('invalid frequency')
        self.frequency = frequency
        self.epoch = 0
        self.last_number = 0
        self.reset('initial')

    def reset(self, reason):
        self.epoch += 1
        self.reset_reason = reason

    def set_frequency(self, frequency):
        if frequency not in FREQUENCIES:
            raise ValueError('invalid frequency')
        if frequency != self.frequency:
            self.frequency = frequency
            self.reset('frequency_changed')


class JHJPolicy(_ScenePolicy):
    def __init__(self, frequency='high'):
        self.recent = deque(maxlen=3)
        super().__init__(frequency)

    def reset(self, reason):
        super().reset(reason)
        self.streak = 0
        self.recent.clear()

    def record(self, number, *, allowed=None, error=None, completed_at=None, prediction=None):
        if type(number) is not int or number <= self.last_number:
            return
        self.last_number = number
        self.streak = min(3, self.streak + 1) if allowed is True and error is None else 0
        self.recent.append(dict(number=number, allowed=allowed, error=error,
                                completed_at=completed_at, frequency=self.frequency,
                                required=FREQUENCIES[self.frequency], streak=self.streak))

    def snapshot(self):
        required = FREQUENCIES[self.frequency]
        return dict(policy='jhj', frequency=self.frequency, required=required,
                    streak=self.streak, condition_met=self.streak >= required,
                    epoch=self.epoch, reset_reason=self.reset_reason,
                    recent=[dict(row) for row in self.recent])


class YSI35Policy(_ScenePolicy):
    """One validated observation per decision, with no accumulated streak."""
    def reset(self, reason):
        super().reset(reason)
        self.score = self.attention = self.hold = None
        self.condition_met = False

    def record(self, number, *, allowed=None, error=None, completed_at=None, prediction=None):
        if type(number) is not int or number <= self.last_number:
            return
        self.last_number = number
        observed = prediction if isinstance(prediction, dict) and error is None else {}
        self.attention = observed.get('attention')
        self.score = observed.get('score')
        verdict = evaluate(self.score, self.attention, self.frequency)
        self.condition_met = allowed is True and verdict.allowed
        self.hold = verdict.reason or (None if self.condition_met else '관측 결과 확인 필요')

    def snapshot(self):
        return dict(policy='v3_5', frequency=self.frequency, threshold=THRESHOLDS[self.frequency],
                    score=self.score, attention=self.attention, condition_met=self.condition_met,
                    epoch=self.epoch, reset_reason=self.reset_reason, hold=self.hold)
