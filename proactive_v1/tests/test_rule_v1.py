"""V1 날짜/규칙/출력 계약. 네트워크·모델·장치 없이 실제 Agent/SQLite를 사용한다."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from proactive_v1.clock import FakeClock
from proactive_v1.models import DeliveryReceipt, DeliveryStatus, SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.storage import SQLiteStore

NOW = datetime(2026, 10, 28, 6, 0, tzinfo=timezone.utc)  # KST 15:00


def task(**changes):
    value = dict(task_id=1, user_id='test-user', title='발표 준비', due_date='2026-10-28',
                 due_time='15:00:00', timezone='Asia/Seoul', scheduled_at='2026-10-28T15:00:00+09:00',
                 time_precision='minute', needs_clarification=False, status='pending')
    return dict(value, **changes)


def scene(**changes):
    return json.dumps(dict(dict(scene='침대에 누워 있다', location='BED', posture='LYING',
                               activity='RESTING', person_count=1, ambiguous=False), **changes), ensure_ascii=False)


@pytest.mark.parametrize('changes,state', [
    ({}, 'REST'), ({'location': 'COMPUTER', 'posture': 'SITTING'}, 'WORK'),
    ({'location': 'SOFA', 'posture': 'SITTING'}, 'REST'),
    ({'activity': 'COMPUTER_USE'}, 'WORK'), ({'activity': 'COOKING'}, 'COOKING'),
    ({'activity': 'EATING'}, 'EATING'), ({'activity': 'CLEANING'}, 'HOUSEWORK'),
    ({'activity': 'SLEEPING'}, 'SLEEP'), ({'ambiguous': True}, 'UNKNOWN'),
    ({'person_count': 0}, 'UNKNOWN'), ({'person_count': 2}, 'UNKNOWN'),
    ({'location': 'OTHER', 'posture': 'STANDING'}, 'UNKNOWN'),
    ({'activity': 'UNKNOWN'}, 'UNKNOWN'),
])
def test_single_frame_rules(changes, state):
    from proactive_v1.household import HouseholdContext
    context = HouseholdContext(max_age_seconds=10)
    assert context.add(context.parse(scene(**changes), NOW), NOW)
    result = context.evaluate(NOW)
    assert result['state'] == state
    assert result['rest_candidate'] is (state == 'REST')
    assert not context.evaluate(NOW + timedelta(seconds=11))['rest_candidate']


def test_invalid_new_scene_cannot_keep_old_rest():
    from proactive_v1.household import HouseholdContext
    context = HouseholdContext(10)
    context.add(context.parse(scene(), NOW), NOW)
    for raw in (scene(location='invented'), scene(person_count=True), '{"scene":"a","scene":"b"}'):
        with pytest.raises(ValueError):
            context.parse(raw, NOW)
    context.invalidate(NOW, 'invalid_model_output')
    assert not context.evaluate(NOW)['rest_candidate']
    assert not context.add(context.parse(scene(), NOW - timedelta(seconds=1)), NOW)


def memory_for(rows=None, clock=None):
    from proactive_v1.future_tasks import FutureTaskMemory
    helper = Mock()
    helper.list_future_tasks.return_value = [task()] if rows is None else rows
    return FutureTaskMemory('test-user', helper, clock or FakeClock(NOW)), helper


@pytest.mark.parametrize('row,count', [
    (task(), 1), (task(status='completed'), 0), (task(status='cancelled'), 0),
    (task(user_id='someone-else'), 0), (task(due_date=None, scheduled_at=None), 0),
    (task(due_date='2026-10-27', scheduled_at='2026-10-27T15:00:00+09:00'), 0),
    (task(scheduled_at='2026-10-28T15:00:00'), 0),
    (task(scheduled_at='2026-10-28T16:00:00+09:00'), 0),
    (task(due_time=None, scheduled_at=None, time_precision='date', needs_clarification=True), 1),
    (task(needs_clarification=True), 0),
    (task(time_precision='unspecified'), 0),
])
def test_server_task_validation(row, count):
    from proactive_v1.future_tasks import FutureTaskDetector
    memory, _ = memory_for([row])
    candidates = FutureTaskDetector(memory.clock).detect(memory.retrieve())
    assert len(candidates) == count
    if candidates:
        assert candidates[0].eligible_at <= NOW < candidates[0].expires_at
        assert '발표 준비' in candidates[0].intervention_content


def test_exact_time_is_not_eligible_early_and_date_only_expires_at_midnight():
    from proactive_v1.future_tasks import FutureTaskDetector
    clock = FakeClock(NOW - timedelta(seconds=1))
    memory, helper = memory_for(clock=clock)
    candidate = FutureTaskDetector(clock).detect(memory.retrieve())[0]
    assert candidate.eligible_at == NOW
    assert candidate.eligible_at > clock.now()
    helper.list_future_tasks.return_value = [task(due_time=None, scheduled_at=None,
        time_precision='date', needs_clarification=True)]
    candidate = FutureTaskDetector(clock).detect(memory.retrieve())[0]
    assert candidate.expires_at == datetime(2026, 10, 28, 15, tzinfo=timezone.utc)
    clock._now = candidate.expires_at
    assert FutureTaskDetector(clock).detect(memory.retrieve()) == []


def service(rows=None, store=None):
    from proactive_v1.rule_service import RuleBasedService
    from proactive_v1.vlm_config import VLMSettings
    memory, helper = memory_for(rows)
    item = RuleBasedService(replace(VLMSettings(), enabled=True),
        SimpleNamespace(is_connected=True, is_session_configured=True, is_responding=False),
        memory=memory, store=store or SQLiteStore(), clock=memory.clock, voice=Mock(), emit=lambda e: None)
    item.model_state = 'ready'
    observe(item)
    item.agent.output = CallbackOutputAdapter(lambda m: DeliveryReceipt(DeliveryStatus.ACCEPTED))
    return item, helper


def observe(item, **changes):
    at = item.clock.now()
    item.last_frame_at, item.frame_error = at, None
    item.accept_observation(item.parse_observation(scene(**changes), at), {})
    item.agent.ingest(SensorSnapshot(at, person_count=1, camera_available=True,
                                   speech_activity=False, audio_available=True, sound_rms=.001))


def test_rest_due_task_direct_no_permission_and_restart_dedup(tmp_path):
    path = tmp_path / 'v1.sqlite3'
    item, _ = service(store=SQLiteStore(path))
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    record = item.agent.logger.get(result.output_id)
    assert record['output_kind'] == 'DIRECT'
    assert record['probe_id'] is None
    assert item.agent.permission.active() is None
    assert item.agent.prepare_playback(result.output_id)
    item.agent.confirm_delivery(result.output_id, delivered=True)
    assert item.agent.tick().action.value == 'WAIT'
    item.store.close()
    restarted, _ = service(store=SQLiteStore(path))
    assert restarted.agent.tick().action.value == 'WAIT'
    restarted.store.close()


def test_work_waits_then_single_rest_frame_allows_due_task():
    item, _ = service()
    item.clock.advance(seconds=1)
    observe(item, location='COMPUTER', posture='SITTING')
    assert item.agent.tick().action.value == 'WAIT'
    item.clock.advance(seconds=1)
    observe(item)
    assert item.agent.tick().action.value == 'INTERVENE'


@pytest.mark.parametrize('rows', [[], [task(status='completed')], [task(title='변경된 일정')],
    [task(due_time='16:00:00', scheduled_at='2026-10-28T16:00:00+09:00')]])
def test_server_change_blocks_reserved_audio(rows):
    item, helper = service()
    result = item.agent.tick()
    helper.list_future_tasks.return_value = rows
    item.agent.refresh_candidates(force=True)
    assert not item.agent.prepare_playback(result.output_id)


def test_server_failure_or_work_blocks_reserved_audio():
    item, helper = service()
    result = item.agent.tick()
    helper.list_future_tasks.side_effect = TimeoutError()
    item.agent.refresh_candidates(force=True)
    assert not item.agent.prepare_playback(result.output_id)
    assert item.agent.tick().action.value == 'WAIT'


def test_pending_task_title_is_not_interpreted_as_completion():
    item, _ = service([task(title='보고서 완료')])
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    assert item.agent.prepare_playback(result.output_id)


@pytest.mark.parametrize('cancel_before_audio', [False, True])
def test_real_voice_event_path_refreshes_tasks_then_acks_playback(cancel_before_audio):
    from proactive_v1.rule_service import RuleBasedVoice
    from proactive_v1.laptop import LaptopSettings
    from proactive_v1.output import RealtimeOutputAdapter
    from proactive_v2.tests.test_visual_intent_live import generated
    item, helper = service()
    played, sent = [], []
    voice = RuleBasedVoice(LaptopSettings(echo_tail_seconds=0), lambda e: None,
                           play=lambda *args: played.append(True) or True)
    voice.runtime = item.runtime
    voice._ws = SimpleNamespace(send=sent.append)
    voice._ready.set()
    item.agent.output = RealtimeOutputAdapter(voice.send_event, voice.is_ready)
    result = item.agent.tick()
    assert json.loads(sent[0])['response']['metadata']['proactive_kind'] == 'DIRECT'
    generated(voice, result, 'direct-test')
    if cancel_before_audio:
        helper.list_future_tasks.return_value = []
    voice.play_output(*voice._play_queue.get_nowait())
    record = item.agent.logger.get(result.output_id)
    assert record['delivery_status'] == ('FAILED' if cancel_before_audio else 'DELIVERED')
    assert played == ([] if cancel_before_audio else [True])
    voice.play_output(result.output_id, b'\0\0')
    assert len(played) == (0 if cancel_before_audio else 1)


def test_pause_is_checked_again_immediately_before_audio():
    item, _ = service()
    result = item.agent.tick()
    assert item.handle_text('/proactive pause')
    assert item.block_reason() is not None
    assert not item.agent.prepare_playback(result.output_id)


def attach_real_voice(item):
    from proactive_v1.rule_service import RuleBasedVoice
    from proactive_v1.laptop import LaptopSettings
    from proactive_v1.output import RealtimeOutputAdapter
    voice = RuleBasedVoice(LaptopSettings(echo_tail_seconds=0), lambda e: None, play=item._play)
    voice.runtime = item.runtime
    voice._ws = SimpleNamespace(send=lambda event: None)
    voice._ready.set()
    item.voice = voice
    item.agent.output = RealtimeOutputAdapter(voice.send_event, voice.is_ready)
    return voice


@pytest.mark.parametrize('change', ['deleted', 'midnight', 'work', 'speech', 'pause'])
def test_final_audio_gate_after_preparation_rechecks_task_and_sensors(change):
    from proactive_v2.tests.test_visual_intent_live import generated
    item, helper = service()
    if change == 'midnight':
        item.clock._now = datetime(2026, 10, 28, 14, 59, 59, tzinfo=timezone.utc)
        observe(item)
    voice = attach_real_voice(item)
    result = item.agent.tick()
    generated(voice, result, 'final-gate')
    def change_after_prepare():
        if change == 'deleted':
            helper.list_future_tasks.return_value = []
            item.agent.refresh_candidates(force=True)
        elif change == 'pause':
            item.handle_text('/proactive pause')
        else:
            item.clock.advance(1)
            observe(item, **({'location': 'COMPUTER', 'posture': 'SITTING'} if change == 'work' else {}))
            if change == 'speech':
                item.agent.ingest(SensorSnapshot(item.clock.now(), speech_activity=True, audio_available=True))
    voice.reset_input = change_after_prepare
    pcm = Mock(return_value=True)
    with patch('proactive_v1.service.play_pcm', pcm), patch('proactive_v1.rule_service.play_pcm', pcm, create=True):
        voice.play_output(*voice._play_queue.get_nowait())
    assert item.agent.logger.get(result.output_id)['delivery_status'] == 'FAILED'
    assert not pcm.called


@pytest.mark.parametrize('started,raises', [(True, False), (True, True), (False, False)])
def test_partial_audio_is_unknown_and_never_retried(started, raises, tmp_path):
    from proactive_v2.tests.test_visual_intent_live import generated
    path = tmp_path / 'partial.sqlite3'
    item, _ = service(store=SQLiteStore(path))
    voice = attach_real_voice(item)
    result = item.agent.tick()
    generated(voice, result, 'partial')
    def play(*args, **kwargs):
        if started and kwargs.get('on_started'):
            kwargs['on_started'](dict(audio_started_at=NOW.isoformat(), timing_source='test'))
        if raises:
            raise OSError('mock speaker failure')
        return False
    with patch('proactive_v1.service.play_pcm', play), patch('proactive_v1.rule_service.play_pcm', play, create=True):
        voice.play_output(*voice._play_queue.get_nowait())
    assert item.agent.logger.get(result.output_id)['delivery_status'] == ('UNKNOWN' if started else 'FAILED')
    item.clock.advance(301)
    observe(item)
    assert item.agent.tick().action.value == ('WAIT' if started else 'INTERVENE')
    if started:
        item.store.close()
        restarted, _ = service(store=SQLiteStore(path))
        assert restarted.agent.tick().action.value == 'WAIT'
        restarted.store.close()
    other, _ = service()
    result = other.agent.tick()
    other.clock.advance(seconds=1)
    observe(other, location='COMPUTER', posture='SITTING')
    assert not other.agent.prepare_playback(result.output_id)


def test_old_snapshot_saturation_and_network_errors_fail_closed():
    item, helper = service()
    item.agent.tick()
    item.clock.advance(seconds=61)
    observe(item)
    assert item.block_reason() is not None
    helper.list_future_tasks.return_value = [task(task_id=i) for i in range(500)]
    item.agent.refresh_candidates(force=True)
    assert item.agent.last_memory_error is not None
    assert item.agent.tick().action.value == 'WAIT'
