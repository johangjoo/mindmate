"""실제 Agent/SQLite로 휴식 근거, 허락, 재생 직전 차단과 재시작을 시험한다."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
import threading
from unittest.mock import Mock

from proactive_v1.clock import FakeClock
from proactive_v1.memory import MockMemoryAdapter
from proactive_v1.models import DeliveryReceipt, DeliveryStatus, SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.storage import SQLiteStore
from proactive_v1.service import ProactiveService
from proactive_v1.vlm_config import VLMSettings
from proactive_v1.tests.test_vlm_context import NOW, observation


def service(facts=None, settings=None, store=None):
    clock = FakeClock(NOW)
    state = SimpleNamespace(is_responding=False, is_connected=True, is_session_configured=True)
    voice = Mock(stop=threading.Event(), last_error=None)
    voice.is_ready.return_value = True
    item = ProactiveService(settings or replace(VLMSettings(), enabled=True), state,
        memory=MockMemoryAdapter(facts if facts is not None else [{'memory_id': 'task',
            'memory_type': 'task', 'content': '발표 준비 미완료', 'created_at': NOW.isoformat()}]),
        store=store or SQLiteStore(), clock=clock, voice=voice, emit=lambda event: None)
    item.model_state = 'ready'
    item.last_frame_at = NOW
    item.frame_error = None
    item.agent.output = CallbackOutputAdapter(lambda m: DeliveryReceipt(DeliveryStatus.ACCEPTED))
    return item


def rest(item):
    for second in (0, 3, 6, 9, 12):
        item.clock._now = NOW + timedelta(seconds=second)
        item.last_frame_at = item.clock.now()
        item.accept_observation(observation(second), {'latency_s': .2})
        item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True,
            speech_activity=False, audio_available=True, sound_rms=.001))


def test_rest_no_task_ignores_and_task_asks_once():
    empty = service([])
    rest(empty)
    assert empty.agent.tick().action.value == 'IGNORE'
    item = service()
    rest(item)
    result = item.agent.tick()
    assert result.action.value == 'ASK_PERMISSION'
    assert item.agent.tick().action.value == 'WAIT'
    record = item.agent.logger.get(result.output_id)
    assert record['situation']['positive'] == 5
    with item.store.lock:
        assert item.store.connection.execute('SELECT count(*) FROM scene_observations').fetchone()[0] == 5


def test_yes_rechecks_rest_before_delivery_and_playback():
    item = service()
    rest(item)
    ask = item.agent.tick()
    assert item.agent.prepare_playback(ask.output_id)
    item.agent.confirm_delivery(ask.output_id, delivered=True)
    response = item.agent.handle_permission(ask.probe_id, '응', response_id='turn-1')
    assert response.accepted
    item.temporal.invalidate(item.clock.now(), 'work_resumed')
    assert item.agent.tick().action.value == 'WAIT'


def test_permission_notification_ack_and_no_retry():
    item = service()
    rest(item)
    ask = item.agent.tick()
    item.agent.prepare_playback(ask.output_id)
    item.agent.confirm_delivery(ask.output_id, delivered=True)
    item.agent.handle_permission(ask.probe_id, '응', response_id='yes-1')
    notification = item.agent.tick()
    assert notification.action.value == 'INTERVENE'
    assert item.agent.prepare_playback(notification.output_id)
    item.agent.confirm_delivery(notification.output_id, delivered=True)
    assert item.agent.tick().action.value == 'IGNORE'
    other = service()
    rest(other)
    ask = other.agent.tick()
    other.agent.prepare_playback(ask.output_id)
    other.agent.confirm_delivery(ask.output_id, delivered=True)
    other.agent.handle_permission(ask.probe_id, '아니', response_id='no-1')
    assert other.agent.tick().action.value == 'WAIT'


def test_conversation_or_dnd_or_model_failure_blocks_and_rechecks_playback():
    for field, value in [('is_responding', True), ('is_connected', False)]:
        item = service()
        rest(item)
        ask = item.agent.tick()
        setattr(item.session, field, value)
        assert not item.agent.prepare_playback(ask.output_id)
    item = service(settings=replace(VLMSettings(), enabled=True, dnd_start='08:00', dnd_end='10:00'))
    rest(item)
    assert item.agent.tick().action.value == 'WAIT'
    item = service()
    rest(item)
    item.model_state = 'failed'
    assert item.agent.tick().action.value == 'WAIT'


def test_restart_keeps_candidate_but_never_restores_rest_evidence(tmp_path):
    path = tmp_path / 'agent.sqlite3'
    item = service(store=SQLiteStore(path))
    rest(item)
    item.agent.refresh_candidates()
    item.store.close()
    restarted = service(store=SQLiteStore(path))
    assert restarted.agent.tick().action.value == 'WAIT'
    assert len(restarted.agent.queue.pending(restarted.clock.now())) == 1


def test_second_person_after_yes_blocks_notification_even_before_next_vlm():
    item = service()
    rest(item)
    ask = item.agent.tick()
    item.agent.prepare_playback(ask.output_id)
    item.agent.confirm_delivery(ask.output_id, delivered=True)
    item.agent.handle_permission(ask.probe_id, '응', response_id='yes-multiple')
    item.clock.advance(.1)
    item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=2, camera_available=True))
    assert item.agent.tick().action.value == 'WAIT'


def test_intentional_shutdown_during_loading_is_not_model_failure():
    item = service()
    def closed_worker():
        item.stop.set()
        raise RuntimeError('worker_closed')
    item.worker = Mock()
    item.worker.start.side_effect = closed_worker
    events = []
    item.emit = events.append
    item._vlm_loop()
    assert item.model_state == 'stopped'
    assert not any(event.get('type') == 'vlm_failed' for event in events)


def test_explicitly_expired_task_is_ignored_even_with_future_deadline():
    item = service([{'memory_id': 'expired', 'memory_type': 'task', 'content': '발표 준비 미완료',
                     'status': 'expired', 'event_time': (NOW + timedelta(hours=1)).isoformat()}])
    rest(item)
    assert item.agent.tick().action.value == 'IGNORE'


def test_gpu_oom_is_visible_without_terminating_main_session():
    from proactive_v1.vlm_process import VLMWorkerError
    item = service()
    item.worker = Mock()
    item.worker.start.side_effect = VLMWorkerError('OutOfMemoryError')
    item._vlm_loop()
    assert item.last_error == 'OutOfMemoryError'
    assert item.model_state == 'failed'
    assert item.session.is_connected
    assert item.agent.tick().action.value == 'WAIT'
