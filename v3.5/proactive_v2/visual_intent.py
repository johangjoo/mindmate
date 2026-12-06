"""단일 VLM 호출의 관측·가설·Decision을 분리한다. 사용자 의도 정답을 주장하지 않는다."""
from dataclasses import asdict,dataclass
import json
from pathlib import Path
import time
from typing import Protocol

from .intent_protocol import POLICIES as DECISION_POLICIES, SCORE_POLICIES, unique_pairs as _unique_pairs, validate_frames
from .score_policy import valid_score

INTENTS={'CONTINUING_ACTIVITY','ENDING_ACTIVITY','TAKING_BREAK','RESTING','RESUMING_ACTIVITY','UNKNOWN'}
ATTENTION_LEVELS = ('FOCUSED', 'CASUAL', 'UNKNOWN')
SCORE_V3_5_INTENT_PROMPT = (
    Path(__file__).resolve().parents[1] / 'prompt.txt'
).read_text(encoding='utf-8').removesuffix('\n')


@dataclass(frozen=True,slots=True)
class VisualObservation:
    past: str
    now: str


@dataclass(frozen=True,slots=True)
class IntentResult:
    raw: str
    observation: VisualObservation | None
    hypothesis: str | None
    decision: str | None
    reason: str | None
    error: str | None
    issues: tuple[str,...]
    attention: str | None = None
    score: float | None = None

    def prediction(self) -> dict | None:
        if self.error or self.observation is None:return None
        result=dict(past=self.observation.past,now=self.observation.now,intent=self.hypothesis,
                    decision=self.decision,reason=self.reason)
        if self.attention is not None:result['attention']=self.attention
        if self.score is not None:result['score']=self.score
        return result


def parse_intent(raw: str, *, decision_policy: str = 'score_v3_5') -> IntentResult:
    """엄격한 구조 검사. 시각 근거와 의미의 완전한 정확성을 보장하지 않는다."""
    try:
        if not isinstance(raw,str) or len(raw)>16000:raise ValueError('response_size')
        p=json.loads(raw,object_pairs_hook=_unique_pairs)
        fields={'past','now','intent','decision','reason'}
        if decision_policy not in DECISION_POLICIES:raise ValueError('invalid_policy')
        if not isinstance(p,dict):raise ValueError('exact_fields')
        score=None
        if decision_policy in SCORE_POLICIES:
            if 'score' not in p:raise ValueError('missing_score')
            if not valid_score(p['score']):raise ValueError('invalid_score')
            score=float(p['score'])
            fields.add('score')
            if 'attention' not in p:raise ValueError('missing_attention')
        if set(p) not in (fields,fields|{'attention'}):raise ValueError('exact_fields')
        if p['intent'] not in INTENTS or p['decision'] not in ('ASK_PERMISSION','WAIT'):raise ValueError('invalid_enum')
        attention=p.get('attention')
        if 'attention' in p and attention not in ATTENTION_LEVELS:raise ValueError('invalid_attention')
        for k in ('past','now','reason'):
            if not isinstance(p[k],str) or not p[k].strip() or len(p[k])>500:raise ValueError('invalid_'+k)
        issues=[]
        if any(len(p[k].split())>limit for k,limit in [('past',8),('now',8),('reason',10)]):issues.append('length_contract')
        casual=attention=='CASUAL'
        if p['decision']=='ASK_PERMISSION' and attention in ('FOCUSED','UNKNOWN'):
            issues.append('review_attention_ask')
        if p['decision']=='ASK_PERMISSION' and not casual and p['intent'] in ('CONTINUING_ACTIVITY','RESUMING_ACTIVITY'):
            issues.append('review_engaged_ask')
        if p['decision']=='ASK_PERMISSION' and not casual and p['intent']=='UNKNOWN':issues.append('review_unknown_ask')
        if p['decision']=='ASK_PERMISSION' and not casual and p['intent']=='ENDING_ACTIVITY':issues.append('review_ending_ask')
        if p['decision']=='WAIT' and p['intent'] in ('RESTING','TAKING_BREAK'):issues.append('review_rest_wait')
        return IntentResult(raw,VisualObservation(p['past'],p['now']),p['intent'],p['decision'],p['reason'],None,tuple(issues),attention,score)
    except (ValueError,TypeError,KeyError,RecursionError) as error:
        return IntentResult(raw,None,None,None,None,'invalid_output: '+str(error),())


class InferenceBackend(Protocol):
    def infer(self,prompt: str,*,frames: list[dict],max_new_tokens: int = 640) -> dict: ...


class VisualIntentEstimator:
    """실제 모델은 주입된 backend에서 단 한 번 호출한다. 모델 출력은 변경하지 않는다."""
    def __init__(self,backend: InferenceBackend,*,max_new_tokens: int = 640,decision_policy: str = 'score_v3_5') -> None:
        if decision_policy not in DECISION_POLICIES:raise ValueError('invalid decision policy')
        self.backend=backend;self.max_new_tokens=max_new_tokens;self.decision_policy=decision_policy

    def estimate(self,frames: list[dict]) -> dict:
        if len(frames)!=3:raise ValueError('three B-10 frames required')
        validate_frames(frames)
        response=self.backend.infer(SCORE_V3_5_INTENT_PROMPT,frames=frames,max_new_tokens=self.max_new_tokens)
        started=time.perf_counter();parsed=parse_intent(response['raw'],decision_policy=self.decision_policy)
        error=response.get('error') or parsed.error
        if self.decision_policy=='focus_aware' and not error and parsed.attention is None:
            error='invalid_output: missing_attention'
        issues=list(parsed.issues)
        if response.get('hit_token_limit'):issues.append('token_budget_reached')
        return dict(response,prediction=None if error else parsed.prediction(),error=error,issues=issues,
                    parse_s=time.perf_counter()-started,observations=None if error else asdict(parsed.observation),
                    intent_is_hypothesis=True)
