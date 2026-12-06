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


def test_v35_sends_leisure_instructions_only_when_selected_and_keeps_score():
    from pathlib import Path
    from unittest.mock import Mock

    m = api()
    frames = [dict(timestamp=t) for t in (10, 15, 20)]
    prediction = dict(past='playing video game', now='holding game controller',
                      intent='CONTINUING_ACTIVITY', attention='CASUAL', decision='ASK_PERMISSION',
                      reason='controller and gameplay visible', score=.76)
    backend = Mock()
    backend.infer.return_value = dict(raw=json.dumps(prediction))
    for policy in ('score_v3', 'score_v3_5'):
        result = m.VisualIntentEstimator(backend, decision_policy=policy).estimate(frames)
        assert result['prediction'] == prediction
    v3, v35 = (call.args[0] for call in backend.infer.call_args_list)
    assert v3 == m.SCORE_INTENT_PROMPT
    assert v35 != v3
    prompt_file = Path(__file__).resolve().parents[2] / 'v3.5' / 'prompt.txt'
    assert v35 == prompt_file.read_text(encoding='utf-8').removesuffix('\n')
    for activity in ('video game', 'TV', 'phone'):
        assert activity in v35


def test_study_contract_success_distinguishes_original_minimal_and_new_intent():
    from experiments.activity_recognition.vlm_ab.intent_study import contract_issues
    assert contract_issues(dict(format='B',prediction={'evidence':' '.join(['word']*13)},issues=[]))==['length_contract']
    assert contract_issues(dict(format='C',prediction=valid(),issues=['length_contract']))==['length_contract']
    assert contract_issues(dict(format='C',prediction=valid(),issues=['review_rest_wait']))==[]
    assert contract_issues(dict(format='A',prediction={},issues=[],hit_token_limit=True))==['token_budget_reached']
