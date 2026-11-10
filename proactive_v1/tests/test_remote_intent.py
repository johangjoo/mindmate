"""Real localhost transport; only the CUDA model is replaced by a fake."""
from contextlib import contextmanager
import json
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import numpy as np
import pytest

from proactive_v1.tests.test_focus_aware import observation
from proactive_v1.tests.test_visual_intent_live import tmp_path

TOKEN = 'test-only-remote-token-123456789'


class Model:
    def __init__(self):
        self.frames = None
        self.closed = False
        self.metadata = {'decision_policy': 'focus_aware'}

    def start(self):
        pass

    def infer(self, frames):
        self.frames = frames
        return dict(raw=observation(), error=None, hit_token_limit=False, latency_s=.1)

    def close(self):
        self.closed = True


@contextmanager
def running_server(model=None):
    from proactive_v1.visual_intent_server import create_server
    model = model or Model()
    server = create_server(('127.0.0.1', 0), TOKEN, lambda: model, 'focus_aware')
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port), model
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def frames():
    return [dict(timestamp=1000 + offset, image=np.full((720, 1280, 3), 120, dtype=np.uint8))
            for offset in (-10, -5, 0)]


def test_device_transports_three_bounded_frames_and_preserves_capture_times():
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    with running_server() as (url, model):
        client = RemoteVisualIntentProcess(url, TOKEN, decision_policy='focus_aware')
        client.start()
        result = client.infer(frames())
        assert json.loads(result['raw'])['attention'] == 'CASUAL'
        assert [f['timestamp'] for f in model.frames] == [990, 995, 1000]
        assert all(max(f['image'].shape[:2]) <= 640 for f in model.frames)
        client.close()
        with pytest.raises(RuntimeError):
            client.infer(frames())
    assert model.closed


def test_authentication_and_policy_mismatch_cannot_start_device():
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    with running_server() as (url, model):
        for token, policy in [('wrong-token', 'focus_aware'), (TOKEN, 'rest_only')]:
            with pytest.raises(RuntimeError):
                RemoteVisualIntentProcess(url, token, decision_policy=policy).start()
        assert model.frames is None


@pytest.mark.parametrize('body', [
    {'id': 'x', 'decision_policy': 'focus_aware', 'frames': []},
    {'id': 'x', 'decision_policy': 'focus_aware', 'frames': [dict(_path='secret', timestamp=x) for x in (0, 5, 10)]},
])
def test_server_rejects_invalid_or_path_based_frames(body):
    with running_server() as (url, model):
        request = Request(url + '/v1/visual-intent', data=json.dumps(body).encode(),
                          headers={'Authorization': 'Bearer ' + TOKEN, 'Content-Type': 'application/json'})
        with pytest.raises(HTTPError) as error:
            urlopen(request, timeout=2)
        assert error.value.code == 400
        assert model.frames is None


def test_remote_selection_does_not_create_local_gpu_worker(monkeypatch):
    from proactive_v1.remote_intent import create_intent_worker, RemoteVisualIntentProcess
    from proactive_v1.vlm_config import VLMSettings
    monkeypatch.setenv('MINDMATE_VLM_SERVER_URL', 'http://127.0.0.1:8765')
    monkeypatch.setenv('MINDMATE_VLM_SERVER_TOKEN', TOKEN)
    worker = create_intent_worker(VLMSettings(), 'focus_aware')
    assert isinstance(worker, RemoteVisualIntentProcess)
    monkeypatch.delenv('MINDMATE_VLM_SERVER_TOKEN')
    with pytest.raises(ValueError):
        create_intent_worker(VLMSettings(), 'focus_aware')


def test_remote_result_is_rechecked_against_current_task_and_focus(tmp_path):
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    from proactive_v1.tests.test_task_reminders import task_v2
    from proactive_v1.tests.test_focus_aware import observe
    item, _ = task_v2(tmp_path)
    try:
        with running_server() as (url, _):
            client = RemoteVisualIntentProcess(url, TOKEN)
            client.start()
            result = client.infer(frames())
            observe(item, result['raw'])
            output = item.agent.tick()
            assert output.action.value == 'INTERVENE'
            observe(item, observation(attention='FOCUSED', decision='WAIT'))
            assert not item.agent.prepare_playback(output.output_id)
            client.close()
    finally:
        item.close()


@pytest.mark.parametrize('result', [
    dict(raw='not json'),
    dict(raw='{"past":"rest","now":"rest","intent":"RESTING","decision":"ASK_PERMISSION","reason":"rest"}'),
    dict(raw=observation(), error='model_failed'),
    dict(raw=observation(), hit_token_limit=True),
])
def test_invalid_model_output_never_becomes_device_permission(result):
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    model = Model()
    model.infer = lambda frames: result
    with running_server(model) as (url, _):
        client = RemoteVisualIntentProcess(url, TOKEN)
        client.start()
        # 형식 오류는 연결 장애가 아니다. 오류 표시가 붙은 결과만 돌려주고 허락으로 해석하지 않는다.
        returned = client.infer(frames())
        assert returned['error']
        client.close()


def test_model_crash_is_recreated_on_next_remote_request():
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    model = Model()
    actual = model.infer
    def fail_once(frames):
        model.infer = actual
        raise RuntimeError('GPU lost')
    model.infer = fail_once
    with running_server(model) as (url, _):
        client = RemoteVisualIntentProcess(url, TOKEN)
        client.start()
        with pytest.raises(RuntimeError):
            client.infer(frames())
        assert model.closed
        assert json.loads(client.infer(frames())['raw'])['attention'] == 'CASUAL'
        client.close()


@pytest.mark.parametrize('field,value', [('id', 'old-request'), ('timestamps', [1, 2, 3]),
                                        ('decision_policy', 'rest_only')])
def test_reply_must_match_request_identity_times_and_policy(monkeypatch, field, value):
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    from proactive_v1.visual_intent_server import _Handler
    original = _Handler._reply
    def reply(handler, status, body):
        if 'result' in body:
            body[field] = value
        return original(handler, status, body)
    monkeypatch.setattr(_Handler, '_reply', reply)
    with running_server() as (url, _):
        client = RemoteVisualIntentProcess(url, TOKEN)
        client.start()
        with pytest.raises(RuntimeError):
            client.infer(frames())
        client.close()


def test_slow_initial_model_load_survives_client_timeout():
    from proactive_v1.remote_intent import RemoteVisualIntentProcess
    model = Model()
    loading = threading.Event()
    release = threading.Event()
    complete = threading.Event()
    def start():
        loading.set()
        assert release.wait(3)
    model.start = start
    original = model.infer
    def infer(items):
        result = original(items)
        complete.set()
        return result
    model.infer = infer
    with running_server(model) as (url, _):
        client = RemoteVisualIntentProcess(url, TOKEN, timeout=.15)
        client.start()
        try:
            with pytest.raises(RuntimeError):
                client.infer(frames())
            assert loading.is_set()
            assert not model.closed
            release.set()
            assert complete.wait(2)
            # Wait for the first HTTP response to release the single-inference gate.
            for _ in range(20):
                try:
                    result = client.infer(frames())
                    break
                except RuntimeError:
                    threading.Event().wait(.02)
            else:
                pytest.fail('server did not recover after client timeout')
            assert json.loads(result['raw'])['attention'] == 'CASUAL'
        finally:
            release.set()
            client.close()


def test_oversize_body_is_rejected_before_read_or_inference():
    from http.client import HTTPConnection
    from proactive_v1.intent_protocol import MAX_REQUEST_BYTES
    with running_server() as (url, model):
        connection = HTTPConnection('127.0.0.1', int(url.rsplit(':', 1)[1]), timeout=2)
        try:
            connection.request('POST', '/v1/visual-intent', body=b'x', headers={
                'Authorization': 'Bearer ' + TOKEN, 'Content-Length': str(MAX_REQUEST_BYTES + 1)})
            assert connection.getresponse().status == 413
            assert model.frames is None
        finally:
            connection.close()
