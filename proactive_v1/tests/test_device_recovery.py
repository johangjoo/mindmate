"""Failure recovery must discard an old ASK and never respawn after close."""
import threading

from proactive_v1.tests.test_visual_intent_live import service, ready, pixels, tmp_path


class Worker:
    process = None
    metadata = {}

    def __init__(self, start=None, infer=None):
        self.start_action = start or (lambda: None)
        self.infer_action = infer or (lambda frames: {})
        self.closed = False

    def start(self):
        self.start_action()

    def infer(self, frames):
        return self.infer_action(frames)

    def close(self):
        self.closed = True


def unavailable():
    raise ConnectionError('offline')


def test_model_failure_discards_ask_then_reconnects(tmp_path):
    item = service(tmp_path)
    ready(item)
    failures = []
    second = Worker(infer=lambda frames: item.stop.set())
    first = Worker(start=unavailable)
    item.worker.close()
    item.worker = first
    item._create_worker = lambda: second
    item.buffer.latest = lambda now: [dict(timestamp=now.timestamp(), image=pixels())]
    def retry(attempt):
        failures.append(item.bridge.latest())
        assert not item.bridge.model_ready
        assert item.agent.tick().action.value == 'WAIT'
        return False
    item._retry_wait = retry
    thread = threading.Thread(target=item._vlm_loop, daemon=True)
    thread.start()
    thread.join(2)
    try:
        assert not thread.is_alive()
        assert failures == [None]
        assert first.closed and second.closed
        assert item.model_state == 'stopped'
    finally:
        item.close()


def test_stop_during_retry_does_not_create_another_model(tmp_path):
    item = service(tmp_path)
    item.worker.close()
    item.worker = Worker(start=unavailable)
    made = []
    item._create_worker = lambda: made.append(True)
    def retry(attempt):
        item.stop.set()
        return True
    item._retry_wait = retry
    try:
        item._vlm_loop()
        assert item.stop.is_set()
        assert made == []
    finally:
        item.close()


def test_sensor_open_failure_recovers_and_closes_devices(tmp_path, monkeypatch):
    from proactive_v1 import laptop_sensors
    item = service(tmp_path)
    ready(item)
    opened = []
    closed = []
    class Sensors:
        def __init__(self, *args, **kwargs):
            opened.append(True)
            if len(opened) == 1:
                raise OSError('camera unplugged')
        def read(self, voice):
            item.stop.set()
            return [], {'camera_open': True, 'audio_blocks': 1}
        def close(self):
            closed.append(True)
    monkeypatch.setattr(laptop_sensors, 'LaptopSensors', Sensors)
    def retry(attempt):
        assert item.bridge.latest() is None
        return False
    item._retry_wait = retry
    try:
        item._sensor_loop()
        assert len(opened) == 2
        assert closed == [True]
    finally:
        item.close()


def test_owned_voice_reconnects_without_reusing_old_output_queue(tmp_path):
    item = service(tmp_path, permission_mode=False)
    ready(item)
    item._owns_voice = True
    first = item.voice
    first.connect.side_effect = ConnectionError('voice disconnected')
    from proactive_v1.visual_intent_live import LiveIntentVoice
    second = LiveIntentVoice(item.devices, item._emit_voice, play=item._play,
                             on_general_speech=item.note_general_speech)
    second.connect = lambda: item.stop.set()
    item._new_voice = lambda: second
    item._retry_wait = lambda attempt: False
    try:
        item._voice_start()
        assert item.voice is second
        assert first.close.called
        assert second.runtime is item.runtime
        assert item.agent.dialogue.voice is second
        assert second._play_queue.empty()
    finally:
        item.close()


def test_long_running_event_log_has_bounded_rotated_history(tmp_path, monkeypatch):
    from proactive_v1 import visual_intent_live
    monkeypatch.setattr(visual_intent_live, 'EVENT_LOG_MAX_BYTES', 2048, raising=False)
    item = service(tmp_path)
    try:
        for i in range(50):
            item.emit(dict(type='diagnostic', sequence=i, detail='x' * 250))
        logs = list(tmp_path.glob('events.jsonl*'))
        assert 2 <= len(logs) <= 3
        assert max(path.stat().st_size for path in logs) < 3000
        assert '"sequence": 49' in (tmp_path / 'events.jsonl').read_text(encoding='utf-8')
    finally:
        item.close()


def test_unplugged_sensor_cleanup_error_does_not_kill_reconnect(tmp_path, monkeypatch):
    from proactive_v1 import laptop_sensors
    item = service(tmp_path)
    opened = []
    class Sensors:
        def __init__(self, *args, **kwargs):
            opened.append(True)
        def read(self, voice):
            if len(opened) == 1:
                raise OSError('USB lost')
            item.stop.set()
            return [], {'camera_open': True, 'audio_blocks': 1}
        def close(self):
            raise OSError('device already gone')
    monkeypatch.setattr(laptop_sensors, 'LaptopSensors', Sensors)
    item._retry_wait = lambda attempt: False
    try:
        item._sensor_loop()
        assert len(opened) == 2
    finally:
        item.close()
