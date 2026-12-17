"""Completed-trial policy, independent of photo capture and observation TTL."""
from collections import deque
from pc_test_app.benchmark_client import YSI_VARIANTS
from proactive.ysi_score import FREQUENCY_LEVELS, THRESHOLDS, evaluate_frequency, valid_score


FREQUENCIES = {'frequent': 1, 'occasional': 2, 'when_needed': 3}


class JudgementPolicy:
    def __init__(self):
        self.policy = 'jhj'
        self.frequency = 'frequent'
        self.epoch = 0
        self.last_number = 0
        self.seen = set()
        self.recent = deque(maxlen=3)
        self.reset('initial')

    @property
    def required(self):
        return 1 if self.policy == 'ysi' else FREQUENCIES[self.frequency]

    @property
    def threshold(self):
        return THRESHOLDS[FREQUENCY_LEVELS[self.frequency]] if self.policy == 'ysi' else None

    def reset(self, reason):
        self.epoch += 1
        self.streak = self.rounds = 0
        self.score = self.effective_allowed = None
        self.recent.clear()
        self.reset_reason = reason

    def metadata(self):
        return dict(judgement_schema=2, policy=self.policy, frequency=self.frequency, required=self.required,
                    policy_epoch=self.epoch, policy_round=self.rounds, streak=self.streak,
                    condition_met=self.streak >= self.required, score=self.score,
                    threshold=self.threshold, effective_allowed=self.effective_allowed)

    def record(self, trial, response):
        # Global trial numbers survive context resets; stale/duplicate delivery cannot count.
        if (trial['number'] <= self.last_number or trial['run_id'] in self.seen
                or trial['status'] not in ('completed', 'error')):
            return self.metadata()
        self.last_number = trial['number']
        self.seen.add(trial['run_id'])
        if trial['status'] == 'error' or not response or response.get('valid') is not True:
            raw = 'error'
        elif response.get('allowed') is True:
            raw = 'allowed'
        elif response.get('allowed') is False:
            raw = 'disallowed'
        else:
            raw = 'unknown'
        self.score = None
        if self.policy == 'ysi':
            prediction = response.get('prediction') if response else None
            if (raw in ('allowed', 'disallowed') and response.get('variant') in YSI_VARIANTS
                    and response['variant'] == trial.get('variant', 'v3')
                    and isinstance(prediction, dict) and valid_score(prediction.get('score'))):
                self.score = prediction['score']
                verdict = evaluate_frequency(self.score, prediction.get('attention'), self.frequency,
                    block_reason='출력 길이 조건 미충족' if 'length_contract' in response.get('issues', []) else None)
                self.effective_allowed = raw == 'allowed' and verdict.allowed
            else:
                raw = 'error'
                self.effective_allowed = None
            # A score is one observation, never a consecutive-completion counter.
            self.streak = 1 if self.effective_allowed is True else 0
        else:
            self.streak = min(3, self.streak + 1) if raw == 'allowed' else 0
            self.effective_allowed = self.streak >= self.required if raw in ('allowed', 'disallowed') else None
        self.rounds += 1
        row = dict(self.metadata(), run_id=trial['run_id'], number=trial['number'],
                   ended_at=trial['ended_at'], raw_verdict=raw, error=trial.get('error'))
        self.recent.append(row)
        return dict(row)

    def snapshot(self):
        return dict(schema=2, **self.metadata(), recent=[dict(row) for row in self.recent],
                    reset_reason=self.reset_reason, expiry='context_only')
