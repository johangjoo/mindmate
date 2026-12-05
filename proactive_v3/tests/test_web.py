import base64
import json
import sys
import threading
from http.client import HTTPConnection
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from proactive_v3.web import create_web_server
from proactive_v3 import web


@pytest.fixture
def site(request):
    model = Mock()
    server = create_web_server(0, lambda: model, getattr(request, 'param', 'score_v3'))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, model
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def request(port, path, body=None, **headers):
    conn = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        headers = {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{port}', **headers}
        conn.request('GET' if body is None else 'POST', path, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def images():
    rng = np.random.default_rng(10)
    return [dict(timestamp=t, jpeg=base64.b64encode(cv2.imencode('.jpg',
                 rng.integers(0, 255, (48, 64, 3), dtype=np.uint8))[1]).decode('ascii'))
            for t in (100, 105, 110)]


def test_settings_and_mock_do_not_load_gpu(site):
    port, model = site
    assert request(port, '/api/settings')[1]['thresholds']['medium'] == .70
    body = dict(score=.72, attention='CASUAL', speaking=True, dnd=False, has_task=True)
    status, result = request(port, '/api/mock', body)
    assert status == 200
    assert result['decision_policy'] == 'score_v3'
    assert [r['passed'] for r in result['levels'].values()] == [False, True, True]
    assert result['levels']['high']['reason'] == '사용자 발화 중'
    model.start.assert_not_called()
    model.infer.assert_not_called()
    assert request(port, '/api/mock', body, Origin='https://elsewhere.invalid')[0] == 403


@pytest.mark.parametrize('site', ['score_v3', 'score_v3_5'], indirect=True)
@pytest.mark.parametrize('score,attention,expected', [(.72, 'CASUAL', None), (.99, 'FOCUSED', '집중 중')])
def test_camera_one_gpu_call_for_all_levels(site, score, attention, expected):
    port, model = site
    policy = request(port, '/api/settings')[1]['decision_policy']
    raw = dict(past='sitting back', now='resting', intent='RESTING', decision='WAIT',
               reason='supported posture', attention=attention, score=score)
    model.infer.return_value = dict(raw=json.dumps(raw))
    status, result = request(port, '/api/observe', dict(id='session-1', frames=images(), decision_policy=policy))
    assert status == 200 and result['id'] == 'session-1'
    assert result['decision_policy'] == policy
    assert result['score'] == score and result['reason'] == raw['reason']
    assert result['levels']['medium']['reason'] == expected and result['decided_at'] > 110
    model.infer.assert_called_once()
    assert [f['timestamp'] for f in model.infer.call_args.args[0]] == [100, 105, 110]


@pytest.mark.parametrize('site', ['score_v3_5'], indirect=True)
def test_v35_rejects_legacy_and_explicit_v3_browser_requests_before_inference(site):
    port, model = site
    for path in ('/api/mock', '/api/observe'):
        for stale in ({}, {'decision_policy': 'score_v3'}):
            status, data = request(port, path, stale)
            assert status == 409 and data['decision_policy'] == 'score_v3_5'
            assert '새로고침' in data['error']
    model.infer.assert_not_called()


def test_invalid_frame_or_model_answer_holds(site):
    port, model = site
    assert request(port, '/api/observe', dict(id='bad', frames=[]))[0] == 400
    model.infer.assert_not_called()
    model.infer.return_value = dict(raw='{}')
    status, data = request(port, '/api/observe', dict(id='bad-score', frames=images()))
    assert status == 422 and '점수' in data['error'] and 'levels' not in data


def test_v35_web_cli_selects_same_policy_for_server_and_model(monkeypatch):
    launch = Mock()
    monkeypatch.setattr(web, 'create_web_server', launch)
    monkeypatch.setattr(sys, 'argv', ['web', '--policy', 'score_v3_5', '--no-browser'])
    web.main()
    _, factory, policy = launch.call_args.args
    assert policy == factory().decision_policy == 'score_v3_5'
