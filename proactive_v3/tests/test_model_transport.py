import base64
import hashlib
from io import BytesIO, StringIO
import json
import sys
import threading
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import numpy as np
import pytest

from proactive_v2.remote_intent import RemoteVisualIntentProcess
from proactive_v2.visual_intent import VisualIntentEstimator, parse_intent
from proactive_v2.visual_intent_process import VisualIntentProcess


def raw(**changes):
    fields = dict(past='folding cloth', now='folding another towel', intent='CONTINUING_ACTIVITY',
                  attention='CASUAL', decision='ASK_PERMISSION', reason='repeated relaxed folding', score=.58)
    return json.dumps({**fields, **changes})


@pytest.mark.parametrize('score', [0, .37, 1])
def test_v3_parser_preserves_score_and_raw_only_in_v3(score):
    text = raw(score=score)
    result = parse_intent(text, decision_policy='score_v3')
    assert result.raw == text and result.error is None
    assert result.score == score and isinstance(result.score, float)
    assert result.prediction() == json.loads(text)
    assert parse_intent(text).error


@pytest.mark.parametrize('value', [None, '0.8', False, True, float('nan'), float('inf'),
                                   -float('inf'), -.001, 1.001, 10**350])
def test_v3_rejects_invalid_scores_without_guessing(value):
    result = parse_intent(raw(score=value), decision_policy='score_v3')
    assert result.error == 'invalid_output: invalid_score'
    assert result.score is None and result.prediction() is None


def test_v2_result_does_not_supply_missing_v3_score():
    fields = json.loads(raw())
    del fields['score']
    text = json.dumps(fields)
    assert parse_intent(text).error is None
    result = parse_intent(text, decision_policy='score_v3')
    assert result.error == 'invalid_output: missing_score'
    assert result.raw == text and result.prediction() is None


def test_focus_parser_still_reads_legacy_five_fields_but_v3_requires_attention():
    fields = json.loads(raw())
    del fields['attention']
    assert parse_intent(json.dumps(fields), decision_policy='score_v3').error == 'invalid_output: missing_attention'
    del fields['score']
    assert parse_intent(json.dumps(fields), decision_policy='focus_aware').error is None


def test_score_policy_uses_one_call_with_original_frames_and_fixed_question():
    backend = Mock()
    backend.infer.return_value = dict(raw=raw(), error=None)
    frames = [dict(timestamp=t) for t in (100, 104, 105)]
    estimator = VisualIntentEstimator(backend, max_new_tokens=160, decision_policy='score_v3')
    assert VisualIntentProcess(decision_policy='score_v3').decision_policy == 'score_v3'
    result = estimator.estimate(frames)
    backend.infer.assert_called_once()
    args, kwargs = backend.infer.call_args
    assert '현재 보이는 장면에서 짧은 일정 알림을 음성으로 전달하기에 얼마나 적절한가?' in args[0]
    assert kwargs['frames'] is frames and kwargs['max_new_tokens'] == 160
    assert result['prediction']['score'] == .58 and result['raw'] == raw()


@pytest.mark.parametrize('policy', ['score_v3', 'score_v3_5'])
def test_visual_intent_server_cli_forwards_score_policy(monkeypatch, policy):
    from proactive_v2 import visual_intent_server
    from unittest.mock import patch

    monkeypatch.setattr(sys, 'argv', ['visual_intent_server', '--policy', policy])
    with patch.object(visual_intent_server, 'create_server') as create:
        visual_intent_server.main()
    _, _, factory, server_policy = create.call_args.args
    assert factory().decision_policy == server_policy == policy


@pytest.mark.parametrize('policy', ['score_v3', 'score_v3_5'])
def test_score_worker_reads_exact_pixels_in_memory(monkeypatch, tmp_path, policy):
    from PIL import Image
    from proactive_v2 import visual_intent_worker

    pixels = np.arange(6 * 5 * 3, dtype=np.uint8).reshape(6, 5, 3)
    png = BytesIO()
    Image.fromarray(pixels).save(png, format='PNG')
    data = png.getvalue()
    backend = Mock(metadata={})

    def infer(prompt, *, frames, max_new_tokens):
        for item in frames:
            assert isinstance(item['_path'], BytesIO)
            with Image.open(item['_path']) as source:
                assert np.array_equal(np.array(source.convert('RGB')), pixels)
        return dict(raw=raw(), error=None)

    backend.infer.side_effect = infer
    frames = [dict(timestamp=t, png=base64.b64encode(data).decode('ascii')) for t in (10, 15, 20)]
    options = dict(max_pixels=262144, max_new_tokens=160, decision_policy=policy)
    monkeypatch.setattr(sys, 'argv', ['worker', json.dumps(options)])
    monkeypatch.setattr(sys, 'stdin', StringIO(json.dumps(dict(id='x', frames=frames)) + '\n'))
    monkeypatch.setattr(visual_intent_worker, 'ROOT', tmp_path)
    monkeypatch.setattr(visual_intent_worker, 'DiagnosticBackend', Mock(return_value=backend))
    monkeypatch.setattr(visual_intent_worker.tempfile, 'TemporaryDirectory',
                        Mock(side_effect=AssertionError('frame directory created')))
    emit = Mock()
    monkeypatch.setattr(visual_intent_worker, 'emit', emit)
    visual_intent_worker.main()
    backend.infer.assert_called_once()
    assert emit.call_args_list[0].args[0]['metadata']['decision_policy'] == policy
    result = emit.call_args.args[0]
    assert result['prediction']['score'] == .58
    assert [f['sha256'] for f in result['input_images']] == [hashlib.sha256(data).hexdigest()] * 3
    assert not any(f.is_file() for f in tmp_path.rglob('*'))


def client(policy='score_v3'):
    return RemoteVisualIntentProcess('http://127.0.0.1:8765', 'test-only-token', decision_policy=policy)


def test_v35_client_rejects_original_v3_server(monkeypatch):
    remote = client('score_v3_5')
    monkeypatch.setattr(remote, '_request', lambda _: dict(protocol=1, decision_policy='score_v3'))
    with pytest.raises(RuntimeError, match='remote_policy_mismatch'):
        remote.start()
    assert remote.metadata is None


def test_callback_gets_exact_jpegs_sent_to_gpu_once(monkeypatch):
    from proactive_v2.visual_intent_server import _decode_frames
    import cv2

    remote = client()
    camera_frames = [dict(timestamp=t, image=np.full((680, 720, 3), t, np.uint8))
                     for t in (10, 15, 20)]
    seen = []

    def request(path, payload=None):
        if path == '/v1/status':
            return dict(protocol=1, decision_policy='score_v3')
        assert path == '/v1/visual-intent' and payload['decision_policy'] == 'score_v3'
        timestamps = [frame['timestamp'] for frame in camera_frames]
        assert [f['timestamp'] for f in seen] == timestamps
        server_frames = _decode_frames(payload['frames'])
        for preview, wire, gpu in zip(seen, payload['frames'], server_frames):
            assert isinstance(preview['jpeg'], bytes) and type(preview['timestamp']) is float
            assert preview['jpeg'] == base64.b64decode(wire['jpeg'])
            decoded = cv2.imdecode(np.frombuffer(preview['jpeg'], dtype=np.uint8), cv2.IMREAD_COLOR)
            assert np.array_equal(decoded, gpu['image']) and max(decoded.shape[:2]) == 640
        return dict(id=payload['id'], timestamps=timestamps, decision_policy='score_v3',
                    result=dict(raw=raw(), error=None))

    monkeypatch.setattr(remote, '_request', request)
    encode = Mock(wraps=cv2.imencode)
    monkeypatch.setattr(cv2, 'imencode', encode)
    remote.start()
    result = remote.infer(camera_frames, on_encoded_frames=seen.extend)
    assert encode.call_count == 3
    assert result['prediction']['score'] == .58


@pytest.mark.parametrize('policy', ['score_v3', 'score_v3_5'])
def test_remote_rechecks_score_if_server_sent_invalid_raw(monkeypatch, policy):
    remote = client(policy)
    remote.metadata = dict(decision_policy=policy)
    frames = [dict(timestamp=t, image=np.zeros((3, 3, 3), np.uint8)) for t in (10, 15, 20)]
    monkeypatch.setattr(remote, '_request', lambda _, payload: dict(
        id=payload['id'], timestamps=[10, 15, 20], decision_policy=policy,
        result=dict(raw=raw(score=True), prediction={'score': 1})))
    result = remote.infer(frames)
    assert result['error'] == 'invalid_output: invalid_score' and result['prediction'] is None


@pytest.mark.parametrize('policy', ['score_v3', 'score_v3_5'])
def test_loopback_server_sends_parsed_score_with_raw_model_output(monkeypatch, policy):
    from proactive_v2.visual_intent_server import create_server
    token = 'test-only-score-model-token'
    backend = Mock()
    backend.infer.return_value = dict(raw=raw(), error=None)
    model = Mock()
    model.infer.side_effect = VisualIntentEstimator(backend, decision_policy=policy).estimate
    server = create_server(('127.0.0.1', 0), token, lambda: model, policy)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    remote = RemoteVisualIntentProcess(f'http://127.0.0.1:{server.server_port}', token, decision_policy=policy)
    request = remote._request

    def inspect_response(path, payload=None):
        response = request(path, payload)
        if payload is not None:
            assert response['result']['prediction']['score'] == .58
            assert response['result']['raw'] == raw()
        return response

    monkeypatch.setattr(remote, '_request', inspect_response)
    try:
        remote.start()
        frames = [dict(timestamp=t, image=np.zeros((6, 5, 3), np.uint8)) for t in (10, 15, 20)]
        assert remote.infer(frames)['prediction']['score'] == .58
        backend.infer.assert_called_once()
    finally:
        remote.close()
        server.shutdown()
        server.server_close()
        thread.join(2)


@pytest.mark.parametrize('exception,code', [
    (HTTPError('private-url', 401, 'secret', {}, BytesIO()), 'remote_http_401'),
    (HTTPError('private-url', 503, 'secret', {}, BytesIO()), 'remote_http_503'),
    (URLError('secret'), 'remote_unavailable'),
    (TimeoutError(), 'remote_timeout'),
    (URLError(TimeoutError()), 'remote_timeout'),
])
def test_remote_errors_separate_http_response_from_unreachable_server(exception, code):
    remote = client()
    remote._http.open = Mock(side_effect=exception)
    with pytest.raises(RuntimeError) as caught:
        remote.start()
    assert str(caught.value) == code
