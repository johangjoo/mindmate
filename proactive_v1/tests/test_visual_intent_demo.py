import json
import pytest

from experiments.activity_recognition.vlm_ab.intent_demo import simulate
from proactive_v1.tests.test_visual_intent_bridge import RAW


def test_demo_requires_permission_to_actually_happen():
    bad=json.loads(RAW);bad['intent']='UNKNOWN'
    with pytest.raises(AssertionError):
        simulate(json.dumps(bad),':memory:','응',expected_first_action='ASK_PERMISSION')


def test_demo_checks_yes_no_and_disabled_routes():
    for answer in ('응','아니',None):
        result=simulate(RAW,':memory:',answer,expected_first_action='ASK_PERMISSION')
        assert result['events'][0]['result']['action']=='ASK_PERMISSION'
    result=simulate(RAW,':memory:',None,enabled=False,expected_first_action='WAIT')
    assert result['messages']==[]
