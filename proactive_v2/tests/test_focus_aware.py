"""집중/가벼운 활동 결과를 실제 Task 예약·재생 검사까지 연결한다. 모델 정확도 시험은 아니다."""
from dataclasses import replace
from datetime import timedelta
import json

import pytest

from proactive_v1.models import SensorSnapshot
from proactive_v1.tests.test_task_reminders import task_v2
from proactive_v2.tests.test_visual_intent_live import pixels, service, ready, tmp_path
from proactive_v2.visual_intent import parse_intent
from proactive_v2.visual_intent_bridge import IntentBridgeSettings


def observation(attention='CASUAL', intent='CONTINUING_ACTIVITY', decision='ASK_PERMISSION'):
    return json.dumps(dict(past='browsing phone', now='casually scrolling phone', intent=intent,
                          attention=attention, decision=decision, reason='casual leisure without focused work'))


def observe(item, raw, image=None):
    image = pixels() if image is None else image
    item.clock.advance(.3)
    item.publish_frame(image, item.clock.now())
    ticket = item.begin_analysis([dict(image=image, timestamp=(item.clock.now()+timedelta(seconds=d)).timestamp())
                                  for d in (-10, -5, 0)])
    item.accept_result(ticket, dict(raw=raw, error=None, latency_s=1))
    item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True,
        audio_available=True, speech_activity=False, sound_rms=.001))


@pytest.mark.parametrize('intent', ['CONTINUING_ACTIVITY', 'ENDING_ACTIVITY', 'RESUMING_ACTIVITY', 'RESTING', 'UNKNOWN'])
def test_casual_activity_reaches_direct_task_delivery_and_dedup(tmp_path, intent):
    item, _ = task_v2(tmp_path)
    try:
        observe(item, observation(intent=intent))
        result = item.agent.tick()
        assert result.action.value == 'INTERVENE'
        assert item.agent.logger.get(result.output_id)['output_kind'] == 'DIRECT'
        assert item.agent.prepare_playback(result.output_id)
        item.agent.confirm_delivery(result.output_id, delivered=True)
        assert item.agent.logger.get(result.output_id)['delivery_status'] == 'DELIVERED'
        assert item.agent.tick().action.value != 'INTERVENE'
    finally:
        item.close()


@pytest.mark.parametrize('attention', ['FOCUSED', 'UNKNOWN'])
def test_focused_or_uncertain_ask_is_kept_for_diagnostics_but_blocked(tmp_path, attention):
    item, _ = task_v2(tmp_path)
    try:
        raw = observation(attention=attention, intent='RESTING')
        observe(item, raw)
        assert item.bridge.latest()['attention'] == attention
        assert item.bridge.latest()['decision'] == 'ASK_PERMISSION'
        assert item.agent.tick().action.value == 'WAIT'
    finally:
        item.close()


@pytest.mark.parametrize('attention', ['CASUAL', 'FOCUSED', 'UNKNOWN'])
def test_attention_contract_retains_observations_and_raw(attention):
    raw = observation(attention=attention)
    result = parse_intent(raw)
    assert result.error is None
    assert result.prediction()['attention'] == attention
    assert result.raw == raw
    assert result.observation.now == 'casually scrolling phone'


@pytest.mark.parametrize('attention', [None, '', 'relaxed', [], True])
def test_invalid_attention_does_not_authorize_output(attention):
    assert parse_intent(observation(attention=attention)).error


def test_legacy_five_field_activity_is_not_silently_treated_as_casual():
    payload = json.loads(observation())
    del payload['attention']
    result = parse_intent(json.dumps(payload))
    assert result.error is None
    assert 'attention' not in result.prediction()
    assert 'review_engaged_ask' in result.issues


def test_new_focused_observation_cancels_reserved_casual_audio(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        observe(item, observation())
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        observe(item, observation(attention='FOCUSED', decision='WAIT'))
        assert not item.agent.prepare_playback(output.output_id)
    finally:
        item.close()


@pytest.mark.parametrize('change', ['speaking', 'absent', 'multiple', 'stale', 'dnd', 'pause'])
def test_casual_never_bypasses_existing_delivery_guards(tmp_path, change):
    item, _ = task_v2(tmp_path)
    try:
        observe(item, observation())
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        item.clock.advance(.3)
        if change in ('speaking', 'absent', 'multiple'):
            item.agent.ingest(SensorSnapshot(item.clock.now(), person_count={'absent': 0, 'multiple': 2}.get(change, 1),
                camera_available=True, audio_available=True, speech_activity=change == 'speaking', sound_rms=.001))
        elif change == 'stale':
            item.clock.advance(11)
        elif change == 'dnd':
            item.bridge.settings = replace(item.bridge.settings, dnd_start='00:00', dnd_end='23:59')
        else:
            item.handle_text('/proactive pause')
        assert not item.agent.prepare_playback(output.output_id)
    finally:
        item.close()


def test_permission_mode_keeps_rest_only_model_and_gate(tmp_path):
    item = service(tmp_path, permission_mode=True)
    try:
        ready(item)
        assert item.worker.decision_policy == 'rest_only'
        observe(item, observation())
        assert item.agent.tick().action.value == 'WAIT'
    finally:
        item.close()


def test_live_default_sends_focus_policy_to_worker(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        assert item.worker.decision_policy == 'focus_aware'
        assert item.situation()['decision_policy'] == 'focus_aware'
    finally:
        item.close()


@pytest.mark.parametrize('permission_mode,blocked', [(False, False), (True, True)])
def test_small_frame_change_is_tolerated_only_in_focus_mode(tmp_path, permission_mode, blocked):
    item = service(tmp_path, permission_mode=permission_mode)
    try:
        ready(item)
        item.clock.advance(.3)
        item.publish_frame(pixels()+15, item.clock.now())
        assert (item.block_reason() == 'scene_changed_since_analysis') is blocked
        if not blocked:
            assert item.block_reason() is None
    finally:
        item.close()


@pytest.mark.parametrize('invalid', [False, True])
def test_focus_mode_still_blocks_large_or_invalid_frame_changes(tmp_path, invalid):
    item, _ = task_v2(tmp_path)
    try:
        observe(item, observation())
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        item.clock.advance(.3)
        item.publish_frame(None if invalid else 255-pixels(), item.clock.now())
        assert not item.agent.prepare_playback(output.output_id)
    finally:
        item.close()


@pytest.mark.parametrize('changes', [dict(decision_policy='allow_all'), dict(focus_scene_change_threshold=float('nan')),
                                   dict(focus_scene_change_threshold=0), dict(focus_scene_change_threshold=1.1)])
def test_invalid_focus_policy_settings_rejected(changes):
    with pytest.raises(ValueError):
        IntentBridgeSettings(**changes)


@pytest.mark.parametrize('policy,missing_is_error', [('focus_aware', True), ('rest_only', False)])
def test_estimator_requires_attention_only_for_new_policy(policy, missing_is_error):
    from proactive_v2.visual_intent import VisualIntentEstimator
    from proactive_v2.tests.test_visual_intent_bridge import RAW
    class Backend:
        def infer(self, prompt, **options):
            return dict(raw=RAW, error=None)
    result = VisualIntentEstimator(Backend(), decision_policy=policy).estimate([dict(timestamp=t) for t in (10, 15, 20)])
    assert bool(result['error']) is missing_is_error
    assert (result['prediction'] is None) is missing_is_error
    assert result['raw'] == RAW


def test_casual_wait_is_not_promoted_to_permission(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        observe(item, observation(decision='WAIT'))
        assert item.bridge.latest()['attention'] == 'CASUAL'
        assert item.agent.tick().action.value == 'WAIT'
    finally:
        item.close()


def test_new_focus_result_blocks_final_pcm_after_initial_approval(tmp_path):
    from unittest.mock import patch
    from proactive_v2.tests.test_visual_intent_live import attach_voice
    item, _ = task_v2(tmp_path)
    try:
        observe(item, observation())
        voice, _, _ = attach_voice(item)
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        assert item.agent.prepare_playback(output.output_id)
        voice._playing_output_id = output.output_id
        observe(item, observation(attention='FOCUSED', decision='WAIT'))
        with patch('proactive_v2.visual_intent_live.play_pcm') as play:
            assert not item._play(b'\0\0', None, voice.stop)
            play.assert_not_called()
    finally:
        item.close()


def test_focus_threshold_also_applies_to_frame_between_selection_and_analysis(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        item.agent.refresh_candidates(force=True)
        item.clock.advance(.3)
        frames = [dict(image=pixels(), timestamp=(item.clock.now()+timedelta(seconds=d)).timestamp())
                  for d in (-10, -5, 0)]
        item.publish_frame(pixels()+15, item.clock.now())
        ticket = item.begin_analysis(frames)
        assert item.accept_result(ticket, dict(raw=observation(), error=None, latency_s=1))
        assert item.block_reason() is None
    finally:
        item.close()
