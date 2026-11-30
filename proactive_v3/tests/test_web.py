import base64
import json
import threading
from http.client import HTTPConnection
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from proactive_v3.web import create_web_server


@pytest.fixture
def site():
    model = Mock()
    server = create_web_server(0, lambda: model)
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
    assert [r['passed'] for r in result['levels'].values()] == [False, True, True]
    assert result['levels']['high']['reason'] == '사용자 발화 중'
    model.start.assert_not_called()
    model.infer.assert_not_called()
    assert request(port, '/api/mock', body, Origin='https://elsewhere.invalid')[0] == 403


@pytest.mark.parametrize('score,attention,expected', [(.72, 'CASUAL', None), (.99, 'FOCUSED', '집중 중')])
def test_camera_one_gpu_call_for_all_levels(site, score, attention, expected):
    port, model = site
    raw = dict(past='sitting back', now='resting', intent='RESTING', decision='WAIT',
               reason='supported posture', attention=attention, score=score)
    model.infer.return_value = dict(raw=json.dumps(raw))
    status, result = request(port, '/api/observe', dict(id='session-1', frames=images()))
    assert status == 200 and result['id'] == 'session-1'
    assert result['score'] == score and result['reason'] == raw['reason']
    assert result['levels']['medium']['reason'] == expected and result['decided_at'] > 110
    model.infer.assert_called_once()
    assert [f['timestamp'] for f in model.infer.call_args.args[0]] == [100, 105, 110]


def test_invalid_frame_or_model_answer_holds(site):
    port, model = site
    assert request(port, '/api/observe', dict(id='bad', frames=[]))[0] == 400
    model.infer.assert_not_called()
    model.infer.return_value = dict(raw='{}')
    status, data = request(port, '/api/observe', dict(id='bad-score', frames=images()))
    assert status == 422 and '점수' in data['error'] and 'levels' not in data
