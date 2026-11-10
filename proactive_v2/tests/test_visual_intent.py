import json
import pytest


def api():
    from proactive_v2 import visual_intent
    return visual_intent


def valid(**changes):
    return dict(past='hands folding cloth',now='cloth aside, body supported back',intent='TAKING_BREAK',
                decision='ASK_PERMISSION',reason='cloth released, resting posture',**changes)


def test_contract_separates_observation_hypothesis_and_decision_without_rewriting():
    m=api();raw=json.dumps(valid())
    result=m.parse_intent(raw)
    assert result.raw==raw and result.error is None
    assert result.observation.past=='hands folding cloth'
    assert result.hypothesis=='TAKING_BREAK' and result.decision=='ASK_PERMISSION'
    p=valid();p.update(intent='CONTINUING_ACTIVITY')
    conflict=m.parse_intent(json.dumps(p))
    assert conflict.decision=='ASK_PERMISSION' and 'review_engaged_ask' in conflict.issues


def test_invalid_enum_duplicate_and_missing_are_not_wait():
    m=api()
    for raw in ('{}','{"past":"a","past":"b"}',json.dumps({**valid(),'intent':'WANTS_HELP'})):
        result=m.parse_intent(raw)
        assert result.error and result.decision is None and result.raw==raw


def test_rest_wait_is_reviewable_not_automatically_rewritten_or_invalid():
    m=api();p={**valid(),'decision':'WAIT','intent':'RESTING'}
    result=m.parse_intent(json.dumps(p))
    assert result.error is None and result.decision=='WAIT'
    assert 'review_rest_wait' in result.issues


def test_estimator_calls_backend_once_and_keeps_raw():
    m=api()
    class Backend:
        calls=0
        def infer(self,prompt,**kwargs):
            self.calls+=1
            assert len(kwargs['frames'])==3
            return dict(raw=json.dumps(valid()),error=None,latency_s=1.,output_tokens=42)
    b=Backend();estimator=m.VisualIntentEstimator(b)
    frames=[dict(timestamp=t) for t in (10,15,20)]
    result=estimator.estimate(frames)
    assert b.calls==1 and result['prediction']['decision']=='ASK_PERMISSION'
    assert result['raw']==json.dumps(valid()) and result['output_tokens']==42
    with pytest.raises(ValueError):estimator.estimate(frames[::-1])
    with pytest.raises(ValueError):estimator.estimate(frames[:1])


def test_study_contract_success_distinguishes_original_minimal_and_new_intent():
    from experiments.activity_recognition.vlm_ab.intent_study import contract_issues
    assert contract_issues(dict(format='B',prediction={'evidence':' '.join(['word']*13)},issues=[]))==['length_contract']
    assert contract_issues(dict(format='C',prediction=valid(),issues=['length_contract']))==['length_contract']
    assert contract_issues(dict(format='C',prediction=valid(),issues=['review_rest_wait']))==[]
    assert contract_issues(dict(format='A',prediction={},issues=[],hit_token_limit=True))==['token_budget_reached']
