"""모의 GPU 결과에서 실제 Task 예약·재생 직전 검사까지 검증한다."""
from dataclasses import replace
from datetime import timedelta
import json
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from proactive_v1.models import DeliveryReceipt, DeliveryStatus, SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.storage import SQLiteStore
from proactive_v1.tests.test_rule_v1 import memory_for, task
from proactive_v1.vlm_config import VLMSettings
from proactive_v2.tests.test_focus_aware import observation, observe
from proactive_v2.tests.test_visual_intent_live import pixels, tmp_path  # noqa: F401
from proactive_v2.tests.test_remote_intent import TOKEN, Model
from proactive_v2.remote_intent import RemoteVisualIntentProcess
from proactive_v2.visual_intent_server import create_server
from proactive_v2.visual_intent_bridge import IntentBridgeSettings
from proactive_v2.visual_intent_live import VisualIntentLiveService
from proactive_v2.score_policy import evaluate


def raw(score, attention='CASUAL', decision='WAIT'):
    return json.dumps(dict(json.loads(observation(attention=attention, decision=decision)), score=score))


@pytest.mark.parametrize('level,threshold', [('low', .85), ('medium', .70), ('high', .55)])
def test_score_threshold_is_inclusive(level, threshold):
    assert evaluate(threshold, 'CASUAL', level).passed
    assert not evaluate(threshold - .01, 'CASUAL', level).passed
    assert evaluate(threshold, 'CASUAL', level).reason is None


@pytest.mark.parametrize('bad', [None, '0.9', True, False, float('nan'), float('inf'), -.1, 1.01, 10**400])
def test_invalid_score_cannot_pass(bad):
    verdict = evaluate(bad, 'CASUAL', 'high')
    assert verdict.passed is None and verdict.reason


@pytest.fixture(params=['score_v3', 'score_v3_5'])
def device(tmp_path, monkeypatch, request):
    memory, helper = memory_for()
    monkeypatch.setenv('MINDMATE_VLM_SERVER_URL', 'http://127.0.0.1')
    monkeypatch.setenv('MINDMATE_VLM_SERVER_TOKEN', TOKEN)
    item = VisualIntentLiveService(VLMSettings(enabled=True),
        SimpleNamespace(is_connected=True, is_session_configured=True, is_responding=False),
        intent_settings=IntentBridgeSettings(enabled=True, decision_policy=request.param),
        memory=memory, clock=memory.clock, store=SQLiteStore(), voice=Mock(),
        run_directory=tmp_path, emit=lambda _: None)
    item.model_state = 'ready'
    item.agent.output = CallbackOutputAdapter(lambda _: DeliveryReceipt(DeliveryStatus.ACCEPTED))
    item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True,
                                    audio_available=True, speech_activity=False, sound_rms=.001))
    try:
        yield item, helper
    finally:
        item.close()


def test_device_waits_for_verified_task_before_first_request(device):
    item, _ = device
    assert item.worker.decision_policy == item.intent_settings.decision_policy
    assert item.intent_settings.inference_requires_task
    assert not item._work_available
    assert not item._inference_needed()
    item.agent.refresh_candidates(force=True)
    assert item._inference_needed()


@pytest.mark.parametrize('policy_args,expected_policy', [
    ([], 'score_v3'), (['--policy', 'score_v3_5'], 'score_v3_5'),
])
def test_v3_entry_point_selects_one_level_and_preserves_task_gate(monkeypatch, policy_args, expected_policy):
    from proactive_v3 import device_runtime
    monkeypatch.setenv('MINDMATE_VLM_SERVER_URL', 'http://127.0.0.1')
    monkeypatch.setenv('MINDMATE_VLM_SERVER_TOKEN', TOKEN)
    monkeypatch.setitem(sys.modules, 'config', Mock())
    monkeypatch.setattr(sys, 'argv', ['device_runtime', '--proactive-level', 'high', *policy_args])
    with patch('proactive_v2.visual_intent_live.VisualIntentLiveService') as service:
        device_runtime.main()
        settings = service.call_args.kwargs['intent_settings']
        assert settings.decision_policy == expected_policy and settings.inference_requires_task
        service.return_value.agent.companion.preferences.update.assert_called_once_with(proactive_level='high')
        service.return_value.start.assert_called_once()


def test_http_score_drives_device_and_rechecks_before_playback(device):
    item, _ = device
    frames = [dict(image=pixels(), timestamp=(item.clock.now() + timedelta(seconds=d)).timestamp())
              for d in (-10, -5, 0)]
    model = Model()
    with patch.object(model, 'infer', return_value=dict(raw=raw(.72), error=None)) as infer:
        policy = item.intent_settings.decision_policy
        server = create_server(('127.0.0.1', 0), TOKEN, lambda: model, policy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = RemoteVisualIntentProcess(f'http://127.0.0.1:{server.server_port}', TOKEN, decision_policy=policy)
        try:
            client.start()
            # 새 관측의 고유 촬영 시각을 유지한다.
            item.clock.advance(.3)
            for frame in frames:
                frame['timestamp'] += .3
            item.publish_frame(frames[-1]['image'], item.clock.now())
            ticket = item.begin_analysis(frames)
            assert item.accept_result(ticket, client.infer(frames))
            assert item.bridge.latest()['score'] == .72
            assert item.bridge.latest()['decision'] == 'WAIT'
            assert item.handle_text('/proactive level low')
            assert item.agent.tick().action.value == 'WAIT'
            assert item.handle_text('/proactive level medium')
            result = item.agent.tick()
            assert result.action.value == 'INTERVENE'
            assert item.agent.logger.get(result.output_id)['situation']['score_policy']['threshold'] == .70
            # 예약 이후에도 같은 원본 점수를 최신 강도로 재검사한다.
            assert item.handle_text('/proactive level low')
            assert not item.agent.prepare_playback(result.output_id)
            infer.assert_called_once()
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join()


@pytest.mark.parametrize('score,attention,decision', [
    (.1, 'CASUAL', 'ASK_PERMISSION'), (1, 'FOCUSED', 'WAIT'), (1, 'UNKNOWN', 'WAIT'),
    (1, 'FOCUSED', 'ASK_PERMISSION'), ('1', 'CASUAL', 'ASK_PERMISSION'),
])
def test_model_decision_cannot_override_policy(device, score, attention, decision):
    item, _ = device
    observe(item, raw(score, attention, decision))
    assert item.agent.tick().action.value == 'WAIT'


def test_bad_score_replaces_last_candidate_with_specific_hold_reason(device):
    item, _ = device
    observe(item, raw(.99))
    item.agent.refresh_candidates(force=True)
    assert item.block_reason() is None
    observe(item, raw('0.99'))
    assert item.bridge.latest() is None
    assert 'invalid_score' in item.block_reason()
    assert item.agent.tick().action.value == 'WAIT'


@pytest.mark.parametrize('change', ['speech', 'people', 'absent', 'stale', 'pause', 'dnd', 'deleted', 'focus'])
def test_new_blocker_after_reservation_prevents_playback(device, change):
    item, helper = device
    observe(item, raw(.99))
    output = item.agent.tick()
    assert output.action.value == 'INTERVENE'
    item.clock.advance(.3)
    if change in ('speech', 'people', 'absent'):
        item.agent.ingest(SensorSnapshot(item.clock.now(), person_count={'people': 2, 'absent': 0}.get(change, 1),
            speech_activity=change == 'speech', camera_available=True, audio_available=True, sound_rms=.001))
    elif change == 'pause':
        item.handle_text('/proactive pause')
    elif change == 'dnd':
        item.bridge.settings = replace(item.bridge.settings, dnd_start='00:00', dnd_end='23:59')
    elif change == 'stale':
        item.clock.advance(30)
    elif change == 'deleted':
        helper.list_future_tasks.return_value = []
        item.agent.refresh_candidates(force=True)
    else:
        observe(item, raw(.99, 'FOCUSED'))
    assert not item.agent.prepare_playback(output.output_id)


def test_delivery_and_missing_tasks_keep_device_inference_off(device):
    item, helper = device
    observe(item, raw(.9))
    output = item.agent.tick()
    assert item.agent.prepare_playback(output.output_id)
    item.agent.confirm_delivery(output.output_id, delivered=True)
    for level in ('high', 'low'):
        item.handle_text('/proactive level ' + level)
        assert item.agent.tick().action.value != 'INTERVENE'
        assert not item._inference_needed()
    helper.list_future_tasks.return_value = []
    item.agent.refresh_candidates(force=True)
    assert not item._inference_needed()


def test_final_pcm_gate_uses_latest_score_after_audio_approval(device):
    item, _ = device
    observe(item, raw(.99))
    output = item.agent.tick()
    assert item.agent.prepare_playback(output.output_id)
    item.voice._playing_output_id = output.output_id
    observe(item, raw(.54, decision='ASK_PERMISSION'))
    with patch('proactive_v2.visual_intent_live.play_pcm') as speaker:
        assert not item._play(b'\0\0', None, threading.Event())
        speaker.assert_not_called()


def test_high_score_and_second_task_do_not_bypass_cooldown(device):
    item, helper = device
    helper.list_future_tasks.return_value = [task(task_id=1), task(task_id=2)]
    observe(item, raw(1.0))
    output = item.agent.tick()
    assert item.agent.prepare_playback(output.output_id)
    item.agent.confirm_delivery(output.output_id, delivered=True)
    item.handle_text('/proactive level high')
    assert len(item.agent.queue.ready(item.clock.now())) == 1
    assert item.agent.tick().reason == 'direct_cooldown_or_no_response'
