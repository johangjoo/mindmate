"""카메라와 HTTP는 대체하고 실제 B10 선택, 비동기 상태 갱신, 점수 파서를 통과한다."""
import base64
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
import sys
from types import SimpleNamespace
import threading
import time
from unittest.mock import Mock

import pytest

from proactive_v3 import camera


def wait_for(check):
    deadline = time.monotonic() + 3
    while not check():
        if time.monotonic() >= deadline:
            pytest.fail('카메라 스레드의 상태 변경 시간 초과')
        time.sleep(.005)


class Frames:
    def __init__(self):
        self.now = datetime.now(timezone.utc)
        self.buffer = camera.B10FrameBuffer()
        for seconds in (-10, -5, 0):
            self.buffer.publish(bytearray([seconds + 10]), self.now + timedelta(seconds=seconds))

    def advance(self):
        self.now += timedelta(seconds=11)
        for seconds in (-10, -5, 0):
            self.buffer.publish(bytearray([seconds + 10]), self.now + timedelta(seconds=seconds))


def raw(score=.63):
    return json.dumps(dict(past='phone down', now='resting', intent='RESTING', decision='WAIT',
                           reason='hands resting', attention='CASUAL', score=score))


@pytest.fixture
def job(monkeypatch):
    monkeypatch.setenv('MINDMATE_VLM_SERVER_URL', 'http://test.invalid')
    monkeypatch.setenv('MINDMATE_VLM_SERVER_TOKEN', 'fixture')
    monkeypatch.setattr(camera, '_sent_frame', lambda row: camera.SentFrame(row['timestamp'], row['jpeg'], b'ppm'))
    observer = camera.CameraObserver()
    observer._camera_running = True
    frames = Frames()
    worker = Mock()
    def successful_reply(values, *, on_encoded_frames):
        on_encoded_frames([dict(timestamp=v['timestamp'], jpeg=bytes(v['image'])) for v in values])
        return {'raw': raw()}

    worker.infer.side_effect = successful_reply
    factory = Mock(return_value=worker)
    monkeypatch.setattr(camera, 'RemoteVisualIntentProcess', factory)
    yield SimpleNamespace(observer=observer, frames=frames, worker=worker, factory=factory)
    observer.close()


def schedule(job):
    job.observer._schedule(job.frames.buffer, job.frames.now)


def observe(job):
    job.observer.observe_once()
    schedule(job)
    wait_for(lambda: not job.observer.snapshot().busy)
    return job.observer.snapshot()


def test_one_request_uses_actual_three_frames_and_never_resubmits_same_ticket(job):
    schedule(job)
    job.factory.assert_not_called()
    state = observe(job)
    job.factory.assert_called_once_with('http://test.invalid', 'fixture', decision_policy='score_v3', timeout=60)
    assert not state.continuous and state.result.frames is state.frames
    assert [f.timestamp - job.frames.now.timestamp() for f in state.frames] == [-10, -5, 0]
    assert [f.jpeg for f in state.frames] == [bytes([0]), bytes([5]), bytes([10])]
    assert (state.result.score, state.result.attention, state.result.past, state.result.now,
            state.result.reason) == (.63, 'CASUAL', 'phone down', 'resting', 'hands resting')
    assert state.result.id and state.result.decided_at > 0
    job.observer.observe_once()
    schedule(job)
    job.worker.infer.assert_called_once()


def test_continuous_stop_during_inference_and_double_click_do_not_queue(job):
    entered, release = threading.Event(), threading.Event()
    infer = job.worker.infer.side_effect

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(2)
        return infer(*args, **kwargs)

    job.worker.infer.side_effect = blocked
    job.observer.start_continuous()
    schedule(job)
    assert entered.wait(2)
    try:
        job.observer.observe_once()
        job.observer.start_continuous()
        schedule(job)
        job.observer.stop_continuous()
        job.observer.observe_once()
    finally:
        release.set()
    wait_for(lambda: not job.observer.snapshot().busy)
    state = job.observer.snapshot()
    assert not state.continuous and state.result.score == .63
    job.frames.advance()
    schedule(job)
    job.worker.infer.assert_called_once()


def test_next_continuous_request_keeps_previous_prediction_with_its_images(job):
    job.observer.start_continuous()
    schedule(job)
    wait_for(lambda: not job.observer.snapshot().busy)
    first = job.observer.snapshot()
    assert first.result is not None
    entered, release = threading.Event(), threading.Event()
    infer = job.worker.infer.side_effect

    def delayed_reply(*args, **kwargs):
        reply = infer(*args, **kwargs)
        entered.set()
        assert release.wait(2)
        return reply

    job.worker.infer.side_effect = delayed_reply
    job.frames.advance()
    job.observer._next_continuous = 0.
    schedule(job)
    try:
        assert entered.wait(2)
        waiting = job.observer.snapshot()
        assert waiting.busy and '판정 중' in waiting.observation_status
        assert waiting.result is first.result and waiting.frames is first.result.frames
    finally:
        release.set()
    wait_for(lambda: not job.observer.snapshot().busy)
    second = job.observer.snapshot()
    assert second.result.id != first.result.id and second.frames is second.result.frames
    assert second.frames[-1].timestamp > first.frames[-1].timestamp


@pytest.mark.parametrize('score', [True, None, '0.75', 1.5])
def test_malformed_score_leaves_last_success_intact_and_reports_failure(job, score):
    first = observe(job)
    assert first.result is not None
    job.frames.advance()
    infer = job.worker.infer.side_effect

    def bad_reply(*args, **kwargs):
        infer(*args, **kwargs)
        return {'raw': raw(score)}

    job.worker.infer.side_effect = bad_reply
    state = observe(job)
    assert state.result is first.result and state.frames is first.result.frames
    assert '응답 오류' in state.observation_status
    failed = state.failed_observation
    assert failed.id != first.result.id and failed.decided_at > 0
    assert failed.score is None and failed.attention == '평가 안 함' and '점수 오류' in failed.reason
    assert failed.frames[-1].timestamp > state.frames[-1].timestamp
    job.frames.advance()
    job.worker.infer.side_effect = infer
    next_success = observe(job)
    assert next_success.result.id != first.result.id and next_success.failed_observation is failed


@pytest.mark.parametrize(('response', 'expected'), [
    ({'raw': '{}', 'error': 'invalid_output: missing_score'}, '점수 누락'),
    ({'raw': raw(), 'hit_token_limit': True}, '길이 제한'),
    ({'raw': 'broken'}, '형식 오류'),
    ({'raw': '', 'error': 'RuntimeError'}, None),
])
def test_model_failures_are_separate_from_worker_failures(job, response, expected):
    infer = job.worker.infer.side_effect

    def bad_reply(*args, **kwargs):
        infer(*args, **kwargs)
        return response

    job.worker.infer.side_effect = bad_reply
    first = observe(job)
    assert first.result is None
    if expected is None:
        assert first.failed_observation is None
    else:
        assert expected in first.failed_observation.reason
        assert first.failed_observation.frames is first.frames
        job.frames.advance()
        assert observe(job).failed_observation.id != first.failed_observation.id


def test_response_without_encoded_images_does_not_create_history(job):
    job.worker.infer.side_effect = lambda *args, **kwargs: {'raw': '{}'}
    state = observe(job)
    assert state.failed_observation is None and state.result is None


@pytest.mark.parametrize(('code', 'message'), [
    ('remote_unavailable', '미연결'), ('remote_http_401', '401'),
    ('remote_timeout', '시간 초과'),
    ('remote_invalid_result', '응답 오류'), ('remote_policy_mismatch', '정책 불일치'),
])
def test_transport_errors_stop_continuous_and_do_not_leak_credentials(job, code, message):
    job.worker.start.side_effect = camera.VLMWorkerError(code)
    job.observer.start_continuous()
    schedule(job)
    wait_for(lambda: not job.observer.snapshot().busy)
    state = job.observer.snapshot()
    assert state.result is None and not state.continuous and message in state.observation_status
    assert state.failed_observation is None
    assert 'fixture' not in state.observation_status
    job.worker.infer.assert_not_called()


def test_missing_configuration_never_uses_a_local_model(job, monkeypatch):
    monkeypatch.delenv('MINDMATE_VLM_SERVER_TOKEN')
    assert '미설정' in observe(job).observation_status
    job.factory.assert_not_called()


def test_quality_hold_carries_score_and_bridge_length_reason(job):
    infer = job.worker.infer.side_effect

    def verbose(*args, **kwargs):
        reply = json.loads(infer(*args, **kwargs)['raw'])
        reply['reason'] = 'the person is resting with their arms down on their seat today'
        return {'raw': json.dumps(reply)}

    job.worker.infer.side_effect = verbose
    result = observe(job).result
    assert result.score == .63 and result.quality_hold == '관측 설명 길이 오류'


def test_close_discards_in_flight_response_and_pixels(job):
    entered, release, closed = threading.Event(), threading.Event(), threading.Event()
    infer = job.worker.infer.side_effect

    def blocked(*args, **kwargs):
        reply = infer(*args, **kwargs)
        entered.set()
        assert release.wait(2)
        return reply

    job.worker.infer.side_effect = blocked
    job.worker.close.side_effect = closed.set
    job.observer.observe_once()
    schedule(job)
    assert entered.wait(2)
    try:
        assert len(job.observer.snapshot().frames) == 3
        job.observer.close()
    finally:
        release.set()
    assert closed.wait(2)
    state = job.observer.snapshot()
    assert state.result is None and state.frames == () and state.preview is None


def test_preview_starts_without_gpu_and_uses_only_one_camera(monkeypatch):
    from unittest.mock import patch

    released = threading.Event()
    device = Mock(is_open=lambda: True, read=lambda: (True, bytearray(b'frame')), close=released.set)
    open_device = Mock(return_value=device)
    monkeypatch.setattr(camera, '_open_device', open_device)
    monkeypatch.setattr(camera, '_thumbnail', lambda *args: b'preview')
    monkeypatch.setattr(camera, '_quality_guard', lambda: SimpleNamespace(check=lambda *args: []))
    with patch.object(camera, 'RemoteVisualIntentProcess') as gpu:
        observer = camera.CameraObserver(3)
        try:
            observer.start_camera()
            observer.start_camera()
            wait_for(lambda: observer.snapshot().preview == b'preview')
            assert observer.snapshot().frames == ()
            observer.observe_once()
            assert '프레임 수집 중' in observer.snapshot().observation_status
            gpu.assert_not_called()
            open_device.assert_called_once_with(3)
        finally:
            observer.close()
        assert released.wait(2)


@pytest.mark.parametrize(('device', 'failure', 'denied', 'message'), [
    (None, PermissionError(), False, '권한 거부'),
    (Mock(is_open=lambda: False), None, False, '열기 실패'),
    (Mock(is_open=lambda: False), None, True, '권한 거부'),
    (Mock(is_open=lambda: True, read=lambda: (False, None)), None, True, '읽기 실패'),
])
def test_camera_failures_release_the_device_and_allow_retry(monkeypatch, device, failure, denied, message):
    open_device = Mock(return_value=device, side_effect=failure)
    monkeypatch.setattr(camera, '_open_device', open_device)
    consent = Mock(return_value=denied)
    monkeypatch.setattr(camera, '_windows_camera_denied', consent)
    monkeypatch.setattr(camera, '_quality_guard', Mock())
    observer = camera.CameraObserver(2)
    try:
        observer.observe_once()
        assert '먼저 카메라' in observer.snapshot().observation_status
        for attempt in (1, 2):
            observer.start_camera()
            wait_for(lambda: message in observer.snapshot().camera_status)
            assert open_device.call_count == attempt
            if device is not None:
                assert device.close.call_count == attempt
        assert consent.call_count == (2 if device is not None and not device.is_open() else 0)
    finally:
        observer.close()


@pytest.mark.parametrize(('root', 'suffix', 'value', 'denied'), [
    ('user', '', 'Deny', True), ('system', '', 'Deny', True),
    ('user', r'\NonPackaged', 'Deny', True), ('system', r'\NonPackaged', 'Deny', True),
    ('user', '', 'Allow', False), ('user', '', 'Prompt', False),
    ('user', '', None, False),
])
def test_windows_camera_consent_only_reports_explicit_deny(monkeypatch, root, suffix, value, denied):
    webcam = r'SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam'
    registry = SimpleNamespace(HKEY_LOCAL_MACHINE='system', HKEY_CURRENT_USER='user',
                               KEY_QUERY_VALUE=1, KEY_WOW64_64KEY=256, REG_SZ=1)

    def open_key(hive, key, reserved, access):
        assert reserved == 0 and access == registry.KEY_QUERY_VALUE | registry.KEY_WOW64_64KEY
        if hive != root or key != webcam + suffix:
            raise FileNotFoundError
        return nullcontext(key)

    def query_value(key, name):
        assert name == 'Value'
        if value is None:
            raise PermissionError
        return value, registry.REG_SZ

    registry.OpenKey = open_key
    registry.QueryValueEx = query_value
    monkeypatch.setitem(sys.modules, 'winreg', registry)
    assert camera._windows_camera_denied() is denied


@pytest.mark.parametrize('policy', ['score_v3', 'score_v3_5'])
def test_transport_and_thumbnail_use_identical_jpeg_bytes(monkeypatch, policy):
    cv2 = pytest.importorskip('cv2')
    np = pytest.importorskip('numpy')
    moment = datetime.now(timezone.utc)
    frames = [dict(timestamp=moment.timestamp() + t, image=np.full((40, 60, 3), value, np.uint8))
              for t, value in ((-10, 10), (-5, 50), (0, 100))]
    transport = camera.RemoteVisualIntentProcess('http://test.invalid', 'fixture', decision_policy=policy)
    received = []

    def mock_request(path, payload=None):
        if path == '/v1/status':
            return {'protocol': 1, 'decision_policy': policy}
        assert payload['decision_policy'] == policy
        received.extend(base64.b64decode(f['jpeg']) for f in payload['frames'])
        return dict(id=payload['id'], decision_policy=policy, timestamps=[f['timestamp'] for f in frames],
                    result=dict(raw=raw()))

    monkeypatch.setenv('MINDMATE_VLM_SERVER_URL', 'http://test.invalid')
    monkeypatch.setenv('MINDMATE_VLM_SERVER_TOKEN', 'fixture')
    monkeypatch.setattr(transport, '_request', mock_request)
    factory = Mock(return_value=transport)
    monkeypatch.setattr(camera, 'RemoteVisualIntentProcess', factory)
    observer = camera.CameraObserver(decision_policy=policy)
    observer._infer(frames, observer._session)
    factory.assert_called_once_with('http://test.invalid', 'fixture', decision_policy=policy, timeout=60)
    sent = observer.snapshot().result.frames
    assert [f.jpeg for f in sent] == received
    assert [f.ppm for f in sent] == [
        camera._thumbnail(cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR), 132, 90)
        for jpeg in received]
