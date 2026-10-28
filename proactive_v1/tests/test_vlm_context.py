"""시각 근거와 시각의 경계를 검증한다. 합성 관측은 활동 인식 정확도 시험이 아니다."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from proactive_v1.vlm_context import SceneObservation, TemporalContext
from proactive_v1.vlm_config import VLMSettings

NOW = datetime(2026, 10, 26, tzinfo=timezone.utc)


def observation(second=0, **changes):
    data = dict(scene='사용자가 작업 도구에서 떨어져 소파에 기대어 있다.',
                visible_actions=['소파에 기대어 있음'], rest_evidence=['작업 도구와 떨어진 기대는 자세'],
                work_evidence=[], rest_candidate=True, ambiguous=False, person_present=True, person_count=1)
    data.update(changes)
    return SceneObservation.parse(json.dumps(data, ensure_ascii=False), NOW + timedelta(seconds=second))


def populated():
    context = TemporalContext(VLMSettings())
    for second in (0, 3, 6, 9, 12):
        context.add(observation(second), NOW + timedelta(seconds=second))
    return context


def test_requires_five_distinct_observations_and_twelve_seconds():
    context = TemporalContext(VLMSettings())
    for second in (0, 1, 2, 3, 4):
        context.add(observation(second), NOW + timedelta(seconds=second))
    assert not context.evaluate(NOW + timedelta(seconds=4))['rest_candidate']
    context = populated()
    assert context.evaluate(NOW + timedelta(seconds=12))['rest_candidate']
    assert not context.add(observation(12), NOW + timedelta(seconds=12))
    assert context.evaluate(NOW + timedelta(seconds=12))['samples'] == 5


@pytest.mark.parametrize('changes', [dict(work_evidence=['키보드 접촉']), dict(ambiguous=True),
    dict(person_present=False, person_count=0), dict(person_count=2), dict(rest_evidence=[])])
def test_current_work_absence_ambiguity_or_missing_positive_evidence_blocks(changes):
    context = populated()
    context.add(observation(15, **changes), NOW + timedelta(seconds=15))
    assert not context.evaluate(NOW + timedelta(seconds=15))['rest_candidate']


def test_failure_and_stale_result_cannot_restore_old_rest():
    context = populated()
    context.invalidate(NOW + timedelta(seconds=13), 'camera_read_error')
    assert not context.add(observation(12.5), NOW + timedelta(seconds=14))
    assert not context.evaluate(NOW + timedelta(seconds=14))['rest_candidate']
    assert not context.add(observation(14), NOW + timedelta(seconds=30))
    assert not context.add(observation(31), NOW + timedelta(seconds=30))


def test_old_observations_expire_without_new_input():
    assert not populated().evaluate(NOW + timedelta(seconds=25))['rest_candidate']


def test_four_positive_of_five_allows_one_earlier_ambiguous_observation():
    context = TemporalContext(VLMSettings())
    for second in (0, 3, 6, 9, 12):
        context.add(observation(second, ambiguous=second == 3), NOW + timedelta(seconds=second))
    assert context.evaluate(NOW + timedelta(seconds=12))['rest_candidate']


@pytest.mark.parametrize('changes', [dict(ambiguous='false'), dict(person_count=True),
    dict(visible_actions='가만히 있음'), dict(scene=''), dict(person_present=False, person_count=1)])
def test_parser_rejects_coercion_and_inconsistent_presence(changes):
    with pytest.raises(ValueError):
        observation(**changes)


def test_timestamp_is_host_capture_time_not_model_claim():
    result = observation(timestamp='2099-01-01T00:00:00Z')
    assert result.timestamp == NOW


@pytest.mark.parametrize('changes', [dict(inference_interval_seconds=0), dict(required_rest=6),
    dict(enabled='yes'), dict(window_seconds=5), dict(dnd_start='25:00')])
def test_invalid_settings_fail_closed(changes):
    with pytest.raises(ValueError):
        VLMSettings(**changes)


@pytest.mark.parametrize('latency', [6.8, 9.0])
def test_operational_window_includes_capture_to_result_delay(latency):
    settings = VLMSettings.from_json(Path(__file__).parents[1] / 'vlm_settings.json')
    context = TemporalContext(settings)
    for index in range(5):
        captured = index * latency
        received = NOW + timedelta(seconds=captured + latency)
        assert context.add(observation(captured), received)
    assert context.evaluate(received)['rest_candidate']
