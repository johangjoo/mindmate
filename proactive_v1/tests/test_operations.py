"""PIR 활성 상태, DB 보관 정책, GPU/음성 복구. 하드웨어·네트워크·유료 API 없이 가상 입력으로 검증한다."""
from datetime import timedelta
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from proactive_v1.lifecycle import RetentionSettings, cleanup_database, cleanup_due, cleanup_run_folders
from proactive_v1.models import SensorSnapshot
from proactive_v1.presence import ACTIVE, GRACE, IDLE, FilePresenceSource, PresenceGate, PresenceSettings
from proactive_v1.storage import SQLiteStore
from proactive_v1.tests.test_focus_aware import observation, observe
from proactive_v1.tests.test_rule_v1 import NOW, task
from proactive_v1.tests.test_task_reminders import task_v2
from proactive_v1.tests.test_visual_intent_live import pixels, tmp_path


class Mono:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def gate(**options):
    clock = Mono()
    return PresenceGate(PresenceSettings(enabled=True, **options), monotonic=clock), clock


# ---------------------------------------------------------------- PIR 상태 머신

def test_starts_idle_and_first_motion_activates():
    item, _ = gate()
    assert item.state() == IDLE
    item.motion(True)
    assert item.state() == ACTIVE


def test_hold_lasts_ten_minutes_after_last_motion_then_confirms_absence():
    item, clock = gate()
    item.motion(True); item.motion(False)
    assert item.state() == GRACE
    clock.t += 599
    assert item.state() == GRACE
    clock.t += 2  # 유지시간은 지났지만 단일 시점의 미검출로 바로 끄지 않는다.
    item.camera(None); item.camera(0)
    assert item.state() == GRACE
    clock.t += 60
    assert item.state() == IDLE


def test_motion_at_nine_minutes_resets_hold():
    item, clock = gate()
    item.motion(True); item.motion(False)
    clock.t += 540
    item.motion(True); item.motion(False)
    clock.t += 599
    assert item.state() == GRACE
    clock.t += 62
    assert item.state() == IDLE


def test_camera_person_keeps_still_user_active_but_not_forever():
    item, clock = gate()
    item.motion(True); item.motion(False)
    for _ in range(20):  # PIR 신호 없이 책상 앞에 계속 앉아 있는 사용자
        clock.t += 50
        item.camera(1)
        assert item.state() == GRACE
    clock.t += 59
    assert item.state() == GRACE
    clock.t += 2  # 최근 카메라 확인이 끊기면 오래된 확인을 계속 쓰지 않는다.
    assert item.state() == IDLE


def test_camera_cannot_wake_idle_and_restart_does_not_reuse_presence():
    item, clock = gate()
    item.camera(1)
    assert item.state() == IDLE
    item.motion(True)
    restarted = PresenceGate(item.settings, monotonic=clock)
    assert restarted.state() == IDLE


def test_sensor_error_never_assumes_presence():
    item, clock = gate(sensor_error_after=3)
    item.motion(True)
    for _ in range(3):
        item.sensor_failed()
    assert item.sensor_error and item.state() == GRACE  # 신호가 끊긴 것으로 보고 유지시간만 적용
    clock.t += 661
    assert item.state() == IDLE
    fresh, _ = gate(sensor_error_after=1)
    fresh.sensor_failed()
    assert fresh.state() == IDLE


def test_repeated_and_flickering_signal():
    item, clock = gate()
    for _ in range(100):
        item.motion(True)
    for value in (False, True, False, True, False):
        clock.t += 1
        item.motion(value)
    clock.t += 600
    assert item.state() == GRACE
    clock.t += 61
    assert item.state() == IDLE


def test_disabled_gate_keeps_development_paths_active():
    assert PresenceGate().state() == ACTIVE


def test_file_source_and_settings_do_not_assume_hardware(tmp_path):
    path = tmp_path / 'pir'
    path.write_text('1')
    assert FilePresenceSource(path).read() is True
    path.write_text('maybe')
    with pytest.raises(ValueError):
        FilePresenceSource(path).read()
    with pytest.raises(ValueError):
        PresenceSettings(enabled=True, source='gpiozero')  # 핀 번호를 가정하지 않는다.
    with pytest.raises(ValueError):
        PresenceSettings.from_dict({'gpio': 17})


def presence_service(tmp_path, **options):
    item, helper = task_v2(tmp_path, presence_settings=PresenceSettings(enabled=True), **options)
    clock = Mono()
    item.presence = PresenceGate(item.presence.settings, monotonic=clock)
    item._presence_state = item.presence.state()
    return item, clock


def test_idle_blocks_speech_and_late_gpu_answer_cannot_authorize(tmp_path):
    item, clock = presence_service(tmp_path)
    try:
        assert item.block_reason() == 'presence_idle'
        assert item.agent.tick().action.value == 'WAIT'
        item.presence.motion(True); assert item.check_presence() == ACTIVE
        item.clock.advance(.3); item.publish_frame(pixels(), item.clock.now())
        ticket = item.begin_analysis([dict(image=pixels(), timestamp=(item.clock.now()+timedelta(seconds=d)).timestamp())
                                      for d in (-10, -5, 0)])
        item.presence.motion(False); clock.t += 661
        assert item.check_presence() == IDLE
        # 활성 상태에서 시작한 GPU 요청의 늦은 ASK
        assert not item.accept_result(ticket, dict(raw=observation(), error=None, latency_s=6))
        assert item.presence.state() == IDLE and item.block_reason() == 'presence_idle'
        item.presence.motion(True); item.check_presence()
        item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True,
            audio_available=True, speech_activity=False, sound_rms=.001))
        assert item.block_reason() is not None  # 재활성 뒤에도 새 관측 전에는 말하지 않는다.
        observe(item, observation())
        assert item.agent.tick().action.value == 'INTERVENE'
    finally:
        item.close()


def test_focused_recheck_still_applies_while_presence_is_active(tmp_path):
    item, clock = presence_service(tmp_path)
    try:
        item.presence.motion(True); item.check_presence()
        observe(item, observation())
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        observe(item, observation(attention='FOCUSED', decision='WAIT'))
        assert not item.agent.prepare_playback(output.output_id)
    finally:
        item.close()


class CountingWorker:
    process = None
    metadata = {}

    def __init__(self, results):
        self.results, self.calls, self.closed = list(results), 0, False

    def start(self):
        pass

    def infer(self, frames):
        self.calls += 1
        result = self.results.pop(0) if self.results else dict(raw=observation(), error=None, latency_s=.1)
        if isinstance(result, Exception):
            raise result
        return result

    def close(self):
        self.closed = True


def run_loop(item, seconds):
    thread = threading.Thread(target=item._vlm_loop, daemon=True)
    thread.start()
    time.sleep(seconds)
    return thread


def test_idle_and_no_task_send_no_gpu_requests(tmp_path):
    from dataclasses import replace
    item, clock = presence_service(tmp_path)
    worker = CountingWorker([])
    item.worker.close(); item.worker = worker
    item.intent_settings = replace(item.intent_settings, inference_requires_task=True)
    item.buffer.latest = lambda now: [dict(timestamp=time.time() + i, image=pixels()) for i in range(3)]
    try:
        thread = run_loop(item, .5)
        assert worker.calls == 0  # IDLE
        item.presence.motion(True); item.check_presence()
        item.agent.refresh_candidates(force=True)
        item._work_available = item._inference_needed()
        assert item._work_available  # 전달 가능한 Task가 있다
        time.sleep(.5)
        assert worker.calls > 0
        item.handle_text('/proactive pause')
        item._work_available = item._inference_needed()
        calls = worker.calls; time.sleep(.5)
        assert not item._work_available and worker.calls <= calls + 1
    finally:
        item.close(); thread.join(3)


def test_sensors_are_not_opened_while_idle(tmp_path, monkeypatch):
    from proactive_v1 import laptop_sensors
    item, clock = presence_service(tmp_path)
    opened = []
    class Sensors:
        def __init__(self, *args, **kwargs):
            opened.append(True)
        def read(self, voice):
            item.stop.set()
            return [SensorSnapshot(item.clock.now(), person_count=1, camera_available=True)], {'camera_open': True, 'audio_blocks': 1}
        def close(self):
            pass
    monkeypatch.setattr(laptop_sensors, 'LaptopSensors', Sensors)
    try:
        thread = threading.Thread(target=item._sensor_loop, daemon=True); thread.start()
        time.sleep(.5)
        assert opened == [] and item.frame_error == 'presence_idle'
        item.presence.motion(True)
        thread.join(3)
        assert opened == [True]
        assert item.presence.snapshot()['seconds_since_camera_person'] is not None
    finally:
        item.close()


# ---------------------------------------------------------------- DB 라이프사이클

def rows(item):
    return item.store.connection.execute('SELECT COUNT(*) FROM decisions').fetchone()[0]


def test_repeated_wait_is_stored_once_and_changes_are_stored(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        item.handle_text('/proactive pause')
        for _ in range(3600):
            item.clock.advance(1)
            item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True,
                audio_available=True, speech_activity=False, sound_rms=.001))
            result = item.agent.tick()
        # 관측 만료로 예측 값이 한 번 바뀌는 것 외에는 같은 보류 상태를 다시 쓰지 않는다(수정 전: 3,600행).
        assert rows(item) <= 2
        assert item.agent.logger.get(result.decision_id)['decision_reason'] == result.reason
        stable = rows(item)
        item.handle_text('/proactive on')
        item.agent.ingest(SensorSnapshot(item.clock.now(), person_count=1, camera_available=True,
            audio_available=True, speech_activity=True, sound_rms=.001))
        item.agent.tick()
        assert rows(item) == stable + 1
    finally:
        item.close()


def test_hold_reason_reads_only_relevant_direct_rows_after_long_run(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        with item.store.transaction():
            payload = json.dumps(dict(output_kind=None, delivery_status='NOT_ATTEMPTED', x='y' * 9000))
            item.store.connection.executemany('INSERT INTO decisions VALUES (?,?,?,?)',
                ((f'w{i}', None, NOW.isoformat(), payload) for i in range(20000)))
        started = time.perf_counter()
        assert item.agent.companion.hold_reason(item.agent) == 'direct_output_pending'
        assert time.perf_counter() - started < .05
        plan = ' '.join(str(r[-1]) for r in item.store.connection.execute(
            "EXPLAIN QUERY PLAN SELECT payload FROM decisions WHERE json_extract(payload,'$.output_kind')='DIRECT'"))
        assert 'decisions_output_kind' in plan
    finally:
        item.close()


def test_week_of_virtual_runtime_keeps_db_bounded_and_protects_tasks(tmp_path):
    rows_ = [task(task_id=1), task(task_id=2, title='세탁')]
    item, helper = task_v2(tmp_path, rows=rows_)
    try:
        delivered = item.agent.tick()
        item.agent.prepare_playback(delivered.output_id)
        item.agent.confirm_delivery(delivered.output_id, delivered=True)
        item.clock.advance(400)
        observe(item, observation(), pixels() // 2 + 7)  # 같은 화면이 오래 이어지면 카메라 정지로 본다
        unknown = item.agent.tick()
        assert unknown.action.value == 'INTERVENE'
        with item.store.transaction():  # 재생 직후 종료한 출력: 전달 여부 불명
            record = item.agent.logger.get(unknown.output_id)
            record.update(delivery_status='UNKNOWN'); item.agent.logger._update(record)
            item.store.connection.execute("UPDATE candidates SET delivery_status='UNKNOWN' WHERE candidate_id=?",
                                          (unknown.candidate_id,))
        settings = RetentionSettings(enabled=True)
        for day in range(8):  # 하루에 상태가 바뀌는 보류 기록 몇 건씩
            for hour in range(0, 24, 6):
                item.clock.advance(6 * 3600)
                item.handle_text('/proactive pause' if hour % 12 else '/proactive on')
                item.agent.tick()
        before = rows(item)
        summary = cleanup_database(item.store, settings, item.clock.now())
        assert summary['deleted']['hold_decisions'] > 0 and rows(item) < before
        oldest = item.store.connection.execute('SELECT MIN(timestamp) FROM decisions WHERE '
            "json_extract(payload,'$.output_kind') IS NULL").fetchone()[0]
        assert oldest >= (item.clock.now() - timedelta(days=7)).isoformat()
        # 전달 이력과 UNKNOWN은 일정 종료 후 30일 전에는 지우지 않는다.
        assert item.agent.logger.get(delivered.output_id)['delivery_status'] == 'DELIVERED'
        assert item.agent.logger.get(unknown.output_id)['delivery_status'] == 'UNKNOWN'
        item.clock.advance(40 * 86400)
        cleanup_database(item.store, settings, item.clock.now())
        with pytest.raises(ValueError):
            item.agent.logger.get(delivered.output_id)  # 일정 종료 + 30일 이후 정리
        assert item.agent.logger.get(unknown.output_id)['delivery_status'] == 'UNKNOWN'
        assert item.agent.queue.get(unknown.candidate_id) is not None
        # 서버가 지난 Task를 다시 돌려줘도 정리된 이력 때문에 재알림하지 않는다.
        item.handle_text('/proactive on')
        item.agent.refresh_candidates(force=True)
        assert item.agent.queue.ready(item.clock.now()) == []
        assert summary['bytes_before'] > 0 and 'last_24h_decisions' in summary
    finally:
        item.close()


def test_pending_task_and_active_output_are_never_cleaned(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        output = item.agent.tick()
        cleanup_database(item.store, RetentionSettings(enabled=True), item.clock.now() + timedelta(days=400))
        assert item.agent.logger.get(output.output_id)['delivery_status'] in ('SENDING', 'ACCEPTED')
        assert item.agent.queue.get(output.candidate_id) is not None
    finally:
        item.close()


def test_daily_schedule_survives_restart_and_prefers_idle(tmp_path):
    path = tmp_path / 'agent.sqlite3'
    settings = RetentionSettings(enabled=True)
    store = SQLiteStore(path)
    assert cleanup_due(store, settings, NOW, idle=False)
    cleanup_database(store, settings, NOW)
    store.close()
    store = SQLiteStore(path)  # 재시작
    try:
        assert not cleanup_due(store, settings, NOW + timedelta(hours=23), idle=True)
        assert not cleanup_due(store, settings, NOW + timedelta(hours=25), idle=False)
        assert cleanup_due(store, settings, NOW + timedelta(hours=25), idle=True)
        assert cleanup_due(store, settings, NOW + timedelta(hours=37), idle=False)
        assert not cleanup_due(store, RetentionSettings(), NOW + timedelta(days=9), idle=True)
    finally:
        store.close()


def test_existing_database_without_new_index_is_upgraded_in_place(tmp_path):
    path = tmp_path / 'old.sqlite3'
    connection = sqlite3.connect(path)
    connection.executescript("""CREATE TABLE decisions (decision_id TEXT PRIMARY KEY, candidate_id TEXT,
        timestamp TEXT NOT NULL, payload TEXT NOT NULL);
        INSERT INTO decisions VALUES ('old', NULL, '2026-10-01T00:00:00+00:00', '{"output_kind": null, "delivery_status": "NOT_ATTEMPTED"}');""")
    connection.commit(); connection.close()
    store = SQLiteStore(path)
    try:
        assert store.connection.execute('SELECT COUNT(*) FROM decisions').fetchone()[0] == 1
        names = {row[1] for row in store.connection.execute("PRAGMA index_list('decisions')")}
        assert 'decisions_output_kind' in names
    finally:
        store.close()


def test_run_folders_follow_retention_and_protect_errors_labels_and_current(tmp_path):
    settings = RetentionSettings(enabled=True)
    now = time.time()
    def folder(name, days, text='{"type": "visual_intent_status"}\n', extra=None):
        path = tmp_path / name
        path.mkdir()
        (path / 'events.jsonl').write_text(text)
        if extra:
            (path / extra).write_text('{}')
        for item in path.iterdir():
            os.utime(item, (now - days * 86400, now - days * 86400))
        return path
    old = folder('20261001T000000-aaaaaaaa', 8)
    error = folder('20261002T000000-bbbbbbbb', 8, '{"type": "vlm_failed"}\n')
    stale_error = folder('20261003T000000-cccccccc', 31, '{"type": "vlm_failed"}\n')
    labels = folder('20261004T000000-dddddddd', 60, extra='participant_labels.jsonl')
    current = folder('20261005T000000-eeeeeeee', 60)
    recent = folder('20261006T000000-ffffffff', 1)
    other = folder('notes', 60)
    result = cleanup_run_folders(tmp_path, current, settings, now)
    assert not old.exists() and not stale_error.exists()
    assert error.exists() and labels.exists() and current.exists() and recent.exists() and other.exists()
    assert result == dict(removed=2, kept_error=1, protected=1)


# ---------------------------------------------------------------- GPU / 음성 / 동시성

def test_backoff_resets_after_success_and_single_bad_output_keeps_worker(tmp_path):
    item, _ = task_v2(tmp_path)
    from proactive_v1.vlm_process import VLMWorkerError
    bad = dict(raw='not json', error='invalid_model_output')
    workers = [CountingWorker([dict(raw=observation(), error=None), bad, dict(raw=observation(), error=None),
                               VLMWorkerError('remote_unavailable')]),
               CountingWorker([dict(raw=observation(), error=None), VLMWorkerError('remote_unavailable')]),
               CountingWorker([bad, bad, bad])]
    from dataclasses import replace
    item.settings = replace(item.settings, inference_interval_seconds=.01)
    item.worker.close(); item.worker = workers.pop(0)
    item._create_worker = lambda: workers.pop(0)
    item.buffer.latest = lambda now: [dict(timestamp=time.time() + i, image=pixels()) for i in range(3)]
    waits = []
    def retry(attempt):
        waits.append(attempt)
        if len(waits) == 3:
            item.stop.set(); return True
        return False
    item._retry_wait = retry
    try:
        item._vlm_loop()
        # 장애 사이에 정상 결과가 있으면 매번 첫 대기(0)부터 다시 시작한다. 한 번의 형식 오류는 worker를 유지한다.
        assert waits[:2] == [0, 0]
        assert waits[2] == 1  # 정상 결과 없이 형식 오류만 연속 3회: 장애로 보고 대기 증가
    finally:
        item.close()


def test_invalid_result_is_never_permission(tmp_path):
    item, _ = task_v2(tmp_path)
    try:
        ticket = item.begin_analysis([dict(image=pixels(), timestamp=(item.clock.now()+timedelta(seconds=d)).timestamp())
                                      for d in (-10, -5, 0)])
        assert not item.accept_result(ticket, dict(raw=observation(), error='invalid_model_output'))
        assert item.bridge.latest() is None and item.agent.tick().action.value == 'WAIT'
    finally:
        item.close()


def test_missing_response_done_releases_reservation_without_old_audio(tmp_path):
    from proactive_v1.laptop import LaptopSettings
    from proactive_v1.laptop_voice import LaptopVoice
    item, _ = task_v2(tmp_path)
    events = []
    voice = LaptopVoice(LaptopSettings(), events.append, play=lambda *a: True)
    voice.runtime = item.runtime
    try:
        output = item.agent.tick()
        assert item.agent.logger.get(output.output_id)['delivery_status'] == 'ACCEPTED'
        voice._requested_output = output.output_id
        voice._requested_at = time.monotonic() - 30
        assert voice.release_stale_output(60) is None  # 아직 생성 중일 수 있다
        voice._requested_at = time.monotonic() - 61
        assert voice.release_stale_output(60) == output.output_id
        assert voice._requested_output is None
        assert item.agent.logger.get(output.output_id)['delivery_status'] == 'FAILED'
        # 늦게 도착한 생성 음성은 버퍼링/재생되지 않는다.
        created = dict(type='response.created', response=dict(id='late', metadata=dict(proactive_output_id=output.output_id)))
        voice.handle_event(created)
        voice.handle_event(dict(type='response.output_audio.delta', response_id='late', delta='AAAA'))
        voice.handle_event(dict(type='response.done', response=dict(id='late', status='completed')))
        assert voice._play_queue.empty() and voice._audio.response_id is None
        assert any(e.get('type') == 'output_request_expired' for e in events)
        # 실패한 출력은 재시도 간격 뒤 다시 판단될 뿐 같은 출력 ID가 재생되지 않는다.
        assert item.agent.logger.get(output.output_id).get('playback_started_at') is None
    finally:
        item.close()


def test_sensor_and_playback_threads_share_context_safely(tmp_path):
    item, _ = task_v2(tmp_path)
    item.voice.speech_active.return_value = False
    errors = []
    stop = threading.Event()
    def ingest():
        clock = item.clock
        while not stop.is_set():
            clock.advance(.001)
            item.agent.ingest(SensorSnapshot(clock.now(), person_count=1, camera_available=True,
                audio_available=True, speech_activity=False, sound_rms=.001))
    def read():
        try:
            for _ in range(150):
                item.dialogue_block_reason()
        except Exception as error:
            errors.append(error)
    writer = threading.Thread(target=ingest, daemon=True)
    writer.start()
    readers = [threading.Thread(target=read) for _ in range(2)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join(30)
    stop.set(); writer.join(5)
    item.close()
    assert errors == [] and not any(reader.is_alive() for reader in readers)
