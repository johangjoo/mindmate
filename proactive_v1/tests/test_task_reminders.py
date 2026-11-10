"""공통 Task 규칙: 서버/장치 없이 실제 큐와 두 서비스의 정책을 검증한다."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from proactive_v1.clock import FakeClock
from proactive_v1.future_tasks import FutureTaskDetector
from proactive_v1.models import DeliveryReceipt, DeliveryStatus, SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.storage import SQLiteStore
from proactive_v1.tests.test_rule_v1 import NOW, task, memory_for, service
from proactive_v2.tests.test_visual_intent_live import pixels, attach_voice, generated, tmp_path
from proactive_v2.tests.test_visual_intent_bridge import RAW


def test_future_task_can_be_reminded_early_and_query_includes_future_dates():
    memory, helper = memory_for([task(due_date='2026-10-29', scheduled_at='2026-10-29T15:00:00+09:00',
        remind_at='2026-10-28T14:00:00+09:00', priority='high')])
    candidates = FutureTaskDetector(memory.clock).detect(memory.retrieve())
    assert len(candidates) == 1
    assert candidates[0].eligible_at == NOW - timedelta(hours=1)
    assert candidates[0].priority == 5
    assert candidates[0].intervention_content == '내일 15시 00분 일정 알림입니다. 발표 준비'
    assert helper.list_future_tasks.call_args.kwargs.get('task_date') is None


@pytest.mark.parametrize('change', [
    {'remind_at': '2026-10-28T14:00:00'}, {'remind_at': 'bad'},
    {'remind_at': '2026-10-29T00:00:00+09:00'}, {'priority': 'urgent'}, {'priority': True},
    {'priority': False}, {'priority': 0}, {'priority': ''},
])
def test_invalid_explicit_reminder_fields_do_not_fall_back(change):
    assert FutureTaskDetector(FakeClock(NOW)).detect([task(**change)]) == []


def test_priority_order_then_oldest_reminder_and_no_early_notification():
    item, _ = service([
        task(task_id=1, priority='normal', remind_at='2026-10-28T10:00:00+09:00'),
        task(task_id=2, priority='high', remind_at='2026-10-28T14:00:00+09:00'),
        task(task_id=3, priority='high', remind_at='2026-10-28T13:00:00+09:00'),
        task(task_id=4, priority='high', remind_at='2026-10-28T16:00:00+09:00'),
    ])
    result = item.agent.tick()
    assert item.agent.queue.get(result.candidate_id).source_memory_id == 'future-task:3'
    item.store.close()


def test_priority_can_drop_without_replaying_delivered_task():
    item, helper = service([task(priority='high')])
    item.agent.refresh_candidates(force=True)
    candidate = item.agent.queue.ready(NOW)[0]
    helper.list_future_tasks.return_value = [task(priority='low')]
    item.agent.refresh_candidates(force=True)
    assert item.agent.queue.get(candidate.candidate_id).priority == 1
    result = item.agent.tick()
    assert item.agent.prepare_playback(result.output_id)
    item.agent.confirm_delivery(result.output_id, delivered=True)
    helper.list_future_tasks.return_value = [task(priority='high')]
    item.agent.refresh_candidates(force=True)
    assert not item.agent.queue.ready(NOW)
    item.store.close()


def test_local_commands_persist_and_invalidate_reserved_audio(tmp_path):
    path = tmp_path / 'tasks.sqlite3'
    item, _ = service(store=SQLiteStore(path))
    output = item.agent.tick()
    assert item.handle_text('/proactive task 1 priority high')
    assert item.handle_text('/proactive task 1 remind 2026-10-28T16:00:00+09:00')
    assert not item.agent.prepare_playback(output.output_id)
    item.store.close()
    restarted, _ = service(store=SQLiteStore(path))
    assert restarted.agent.tick().action.value == 'WAIT'
    candidate = restarted.agent.queue.pending(NOW)[0]
    assert candidate.priority == 5 and candidate.eligible_at == NOW + timedelta(hours=1)
    assert restarted.handle_text('/proactive task 1 reset')
    restarted.agent.refresh_candidates(force=True)
    # 이전 출력은 재생 전 실패했으므로 기존 30초 재시도 간격도 유지한다.
    assert restarted.agent.queue.ready(NOW + timedelta(seconds=31))[0].priority == 3
    restarted.store.close()


def task_v2(tmp_path, store=None, rows=None, save_test_frames=False, **options):
    from proactive_v2.visual_intent_live import VisualIntentLiveService
    from proactive_v1.vlm_config import VLMSettings
    from proactive_v2.visual_intent_bridge import IntentBridgeSettings
    memory, helper = memory_for(rows)
    voice = Mock()
    voice.is_ready.return_value = voice.audio_ready.return_value = True
    item = VisualIntentLiveService(replace(VLMSettings(), enabled=True),
        SimpleNamespace(is_connected=True, is_session_configured=True, is_responding=False),
        intent_settings=IntentBridgeSettings(enabled=True, save_test_frames=save_test_frames), memory=memory, store=store or SQLiteStore(),
        clock=memory.clock, voice=voice, run_directory=tmp_path, emit=lambda e: None, **options)
    item.model_state = 'ready'
    item.bridge.model_ready = True
    item.publish_frame(pixels(), NOW)
    ticket = item.begin_analysis([dict(image=pixels(), timestamp=(NOW + timedelta(seconds=d)).timestamp())
                                  for d in (-10, -5, 0)])
    item.accept_result(ticket, dict(raw=RAW, error=None, latency_s=1))
    item.agent.ingest(SensorSnapshot(NOW, person_count=1, camera_available=True,
        audio_available=True, speech_activity=False, sound_rms=.001))
    item.agent.output = CallbackOutputAdapter(lambda m: DeliveryReceipt(DeliveryStatus.ACCEPTED))
    return item, helper


def test_v2_keeps_shared_task_settings_but_does_not_rank_by_content_priority(tmp_path):
    item, _ = task_v2(tmp_path, rows=[task(task_id=1, remind_at='2026-10-28T14:00:00+09:00'),
                                  task(task_id=2, priority='high')])
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    assert item.agent.queue.get(result.candidate_id).source_memory_id == 'future-task:1'
    assert item.agent.logger.get(result.output_id)['output_kind'] == 'DIRECT'
    assert item.agent.settings.memory_refresh_seconds == 30
    assert item.handle_text('/proactive task 2 priority low')
    item.close()


def test_v2_refreshes_server_before_voice_and_blocks_deleted_task(tmp_path):
    item, helper = task_v2(tmp_path)
    voice, _, played = attach_voice(item)
    item.agent.output = CallbackOutputAdapter(item._deliver)
    result = item.agent.tick()
    assert result.action.value == 'INTERVENE'
    generated(voice, result, 'task-audio')
    helper.list_future_tasks.return_value = []
    voice.play_output(*voice._play_queue.get_nowait())
    assert not played
    assert item.agent.logger.get(result.output_id)['delivery_status'] == 'FAILED'
    item.close()


def test_switching_v1_to_v2_keeps_delivery_history(tmp_path):
    path = tmp_path / 'shared.sqlite3'
    first, _ = service(store=SQLiteStore(path))
    output = first.agent.tick()
    assert first.agent.prepare_playback(output.output_id)
    first.agent.confirm_delivery(output.output_id, delivered=True)
    first.store.close()
    second, _ = task_v2(tmp_path, store=SQLiteStore(path))
    assert second.agent.tick().action.value == 'WAIT'
    assert not second.agent.queue.ready(NOW)
    second.close()


def test_settings_are_user_scoped_and_other_connection_invalidates_snapshot(tmp_path):
    from proactive_v1.task_notifications import TaskReminderSettings
    path = tmp_path / 'shared-settings.sqlite3'
    item, _ = service(store=SQLiteStore(path))
    other = SQLiteStore(path)
    try:
        item.agent.refresh_candidates(force=True)
        settings = TaskReminderSettings(other, 'someone-else')
        settings.update(1, 'priority', 'high')
        assert item.agent.memory.fresh()
        assert item.agent.memory.settings.get_all() == {}
        TaskReminderSettings(other, 'test-user').update(1, 'priority', 'low')
        assert not item.agent.memory.fresh()
        item.agent.refresh_candidates(force=True)
        assert item.agent.queue.ready(NOW)[0].priority == 1
    finally:
        item.store.close()
        other.close()


@pytest.mark.parametrize('command', [
    '/proactive task 1 priority urgent', '/proactive task 1 remind bad',
    '/proactive task 1 remind 2026-10-28T17:00:00',
    '/proactive task 1 remind 2026-10-29T00:00:00+09:00', '/proactive task 999 priority high',
])
def test_invalid_commands_do_not_change_settings(command):
    item, _ = service()
    try:
        item.agent.refresh_candidates(force=True)
        events = []
        item.emit = events.append
        assert item.handle_text(command)
        assert events[-1]['type'] == 'task_reminder_rejected'
        assert item.agent.memory.settings.get_all() == {}
    finally:
        item.store.close()


def test_default_versions_open_same_user_database(tmp_path):
    from proactive_v1.rule_service import RuleBasedService
    from proactive_v2.visual_intent_live import VisualIntentLiveService
    from proactive_v1.vlm_config import VLMSettings
    memory, _ = memory_for()
    session = SimpleNamespace(is_connected=True, is_session_configured=True, is_responding=False)
    with patch('proactive_v1.service.SQLiteStore', return_value=SQLiteStore()) as v1_store:
        v1 = RuleBasedService(VLMSettings(), session, memory=memory, clock=memory.clock, voice=Mock())
    memory2, _ = memory_for()
    with patch('proactive_v2.visual_intent_live.SQLiteStore', return_value=SQLiteStore()) as v2_store:
        v2 = VisualIntentLiveService(VLMSettings(), session, memory=memory2, clock=memory2.clock,
            voice=Mock(), emit=lambda e: None, run_directory=tmp_path)
    try:
        assert v1_store.call_count == v2_store.call_count == 1
        assert v1_store.call_args.args[0] == v2_store.call_args.args[0]
    finally:
        v1.close()
        v2.close()


def test_explicit_v2_test_task_is_isolated_and_available_on_server_failure(tmp_path):
    item, helper = task_v2(tmp_path, rows=[], test_task='테스트 발표 준비')
    try:
        helper.list_future_tasks.side_effect = TimeoutError()
        result = item.agent.tick()
        assert result.action.value == 'INTERVENE'
        assert item.agent.queue.get(result.candidate_id).source_memory_id == item.agent.memory.test_source
        assert item.task_mode == 'real_tasks_plus_explicit_test'
    finally:
        item.close()


@pytest.mark.parametrize('change', ['delete', 'stale', 'midnight', 'work'])
def test_v2_final_pcm_check_blocks_changed_task_or_context(tmp_path, change):
    item, helper = task_v2(tmp_path)
    voice, _, _ = attach_voice(item)
    item.agent.output = CallbackOutputAdapter(item._deliver)
    voice._play = item._play
    result = item.agent.tick()
    assert item.agent.prepare_playback(result.output_id)
    voice._playing_output_id = result.output_id
    if change == 'delete':
        helper.list_future_tasks.return_value = []
        item.agent.refresh_candidates(force=True)
    elif change == 'stale':
        item.agent.memory.fetched_at = NOW - timedelta(seconds=61)
    elif change == 'midnight':
        item.clock.advance(seconds=9 * 3600)
    else:
        item.bridge.invalidate('working again')
    with patch('proactive_v2.visual_intent_live.play_pcm') as play:
        assert not item._play(b'\0\0', None, voice.stop)
        play.assert_not_called()
    item.close()


def test_explicit_task_mode_keeps_requested_frame_export(tmp_path):
    item, _ = task_v2(tmp_path, rows=[], test_task='테스트 할 일', save_test_frames=True)
    try:
        assert item._test_frames_saved
        assert len(list((tmp_path / 'test_input').glob('*.png'))) == 3
    finally:
        item.close()


def test_explicit_task_settings_affect_the_test_candidate(tmp_path):
    item, _ = task_v2(tmp_path, rows=[], test_task='테스트 할 일')
    try:
        item.agent.refresh_candidates(force=True)
        identity = item.agent.memory.test_row['task_id']
        assert item.handle_text(f'/proactive task {identity} priority high')
        assert item.handle_text(f'/proactive task {identity} remind 2026-10-28T16:00:00+09:00')
        item.agent.refresh_candidates(force=True)
        candidate = item.agent.queue.pending(NOW)[0]
        assert candidate.priority == 5
        assert candidate.eligible_at == NOW + timedelta(hours=1)
        assert not item.agent.queue.ready(NOW)
    finally:
        item.close()


@pytest.mark.parametrize('due_date,precision,expected', [
    ('2026-10-28', 'minute', '15시 00분 일정 알림입니다. 발표 준비'),
    ('2026-10-29', 'minute', '내일 15시 00분 일정 알림입니다. 발표 준비'),
    ('2026-10-30', 'minute', '모레 15시 00분 일정 알림입니다. 발표 준비'),
    ('2026-11-05', 'minute', '11월 5일 15시 00분 일정 알림입니다. 발표 준비'),
    ('2026-10-28', 'date', '할 일 알림입니다. 발표 준비'),
    ('2026-10-29', 'date', '내일 할 일 알림입니다. 발표 준비'),
])
def test_reminder_wording_uses_spoken_relative_day(due_date, precision, expected):
    fields = dict(due_date=due_date, scheduled_at=f'{due_date}T15:00:00+09:00', remind_at='2026-10-28T14:00:00+09:00')
    if precision == 'date':
        fields.update(time_precision='date', due_time=None, scheduled_at=None, needs_clarification=True)
    [candidate] = FutureTaskDetector(FakeClock(NOW)).detect([task(**fields)])
    assert candidate.intervention_content == expected


def test_stored_task_wording_follows_the_new_day(tmp_path):
    from proactive_v1.storage import InterventionQueue
    fact = task(due_date='2026-10-29', scheduled_at='2026-10-29T15:00:00+09:00', remind_at='2026-10-28T14:00:00+09:00')
    store = SQLiteStore(tmp_path / 'tasks.sqlite3')
    try:
        queue = InterventionQueue(store)
        [before] = FutureTaskDetector(FakeClock(NOW)).detect([fact])
        assert queue.add(before)
        [after] = FutureTaskDetector(FakeClock(NOW + timedelta(days=1))).detect([fact])
        assert after.dedup_key == before.dedup_key and not queue.add(after)
        assert queue.get(before.candidate_id).intervention_content == '15시 00분 일정 알림입니다. 발표 준비'
    finally:
        store.close()
