import base64
import copy
import json
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import local_server
KIT = Path(__file__).resolve().parents[1]/'kit'
# The HTTP client imports proactive too; verify and select the pinned server first.
local_server.verified_snapshot(KIT/'snapshot')
import http_benchmark as bench


def response(body):
    return dict(schema=1, request_id=body['request_id'], variant=body['variant'],
                observed_at=body['frames'][-1]['timestamp'], frame_count=len(body['frames']),
                valid=True, allowed=False, now='PRIVATE OBSERVATION',
                prediction={'now': 'PRIVATE OBSERVATION'}, error=None,
                generation_s=.01, preprocess_s=.001, postprocess_s=.001,
                setup_s=0, decode_s=.001, server_s=.013, input_tokens=1299, output_tokens=41,
                run_index=1, server_instance='synthetic-test', model_loaded_for_request=False,
                config=dict(prompt_id='ysi-v2-rest-legacy', language='en', max_pixels=262144,
                            max_new_tokens=160, verdict_basis='intent', unknown='PRIVATE'),
                ysi_ref='6ef65674de00b138c2968648a9faf32037b694fa', reminder_enabled=False,
                prompt_sha256='a'*64, request_prompt_sha256='b'*64, issues=['PRIVATE ISSUE'])


class LocalHTTPTests(unittest.TestCase):
    def test_token_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'token'
            for value in ('short', 'x'*20+' '+'x'*20):
                path.write_text(value, 'ascii')
                with self.assertRaises(ValueError):
                    local_server.read_token(path)
            path.write_text('x'*48+'\n', 'ascii')
            self.assertEqual(local_server.read_token(path), 'x'*48)

    def test_snapshot_verifies_source_and_import_origin(self):
        server = local_server.verified_snapshot(KIT/'snapshot')
        self.assertTrue(Path(server.__file__).resolve().is_relative_to((KIT/'snapshot').resolve()))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'snapshot').mkdir()
            manifest = json.loads((KIT/'manifest.json').read_text('utf-8'))
            (root/'manifest.json').write_text(json.dumps(manifest), 'utf-8')
            with self.assertRaises(FileNotFoundError):
                local_server.verified_snapshot(root/'snapshot')

    def test_launcher_preloads_and_cannot_select_external_host(self):
        calls = []
        backend = types.SimpleNamespace(load=lambda: calls.append('load'))
        module = types.SimpleNamespace(QwenBackend=lambda model: backend,
                                       create_app=lambda token, instance: 'test-app')
        with patch.object(local_server, 'read_token', return_value='x'*48), \
             patch.object(local_server, 'verified_snapshot', return_value=module), \
             patch('uvicorn.run') as run:
            self.assertEqual(local_server.main(['--source-root', str(KIT/'snapshot'), '--model', 'unused', '--token-file', 'unused']), 0)
        self.assertEqual(calls, ['load'])
        run.assert_called_once_with('test-app', host='127.0.0.1', port=18770, access_log=False)
        with self.assertRaises(SystemExit):
            local_server.main(['--source-root', 'x', '--model', 'x', '--token-file', 'x', '--host', '0.0.0.0'])

    def test_original_app_auth_health_and_benchmark_response(self):
        server = local_server.verified_snapshot(KIT/'snapshot')
        token = 'x'*48
        body = bench.request_body(bench.fixture_bytes(KIT/'fixtures'), 'v2_legacy')
        expected = response(body)
        class Runner:
            def infer(self, variant, frames):
                self.seen = (variant, frames)
                exclude = {'schema','request_id','variant','observed_at','frame_count','decode_s','server_s'}
                return {key: value for key, value in expected.items() if key not in exclude}
        runner = Runner()
        client = TestClient(server.create_app(token, types.SimpleNamespace(model=object()), benchmark_runner=runner))
        self.assertEqual(client.get('/health').status_code, 401)
        self.assertEqual(client.post('/v1/benchmark', json=body).status_code, 401)
        headers = {'Authorization': 'Bearer '+token}
        self.assertEqual(client.get('/health', headers=headers).json(), dict(status='ready', busy=False))
        result = client.post('/v1/benchmark', headers=headers, json=body)
        self.assertEqual(result.status_code, 200)
        validated = bench.validate_response(result.json(), body['request_id'], body['variant'], body['frames'])
        self.assertEqual(validated['input_tokens'], 1299)
        self.assertEqual(runner.seen[0], 'v2_legacy')
        self.assertEqual([frame['timestamp'] for frame in runner.seen[1]], [frame['timestamp'] for frame in body['frames']])
        stale = copy.deepcopy(body)
        for frame in stale['frames']:
            frame['timestamp'] -= 60
        self.assertEqual(client.post('/v1/benchmark', headers=headers, json=stale).status_code, 422)

    def test_only_fixed_fixtures_and_timestamp_offsets(self):
        images = bench.fixture_bytes(KIT/'fixtures')
        body = bench.request_body(images, 'v2_legacy', 1000)
        self.assertEqual([frame['timestamp'] for frame in body['frames']], [990, 995, 1000])
        self.assertEqual([base64.b64decode(frame['jpeg']) for frame in body['frames']], images)
        self.assertEqual(bench.request_body(images, 'v1', 1000)['frames'][0]['timestamp'], 1000)
        with tempfile.TemporaryDirectory() as directory:
            for index in range(3):
                (Path(directory)/f'{index}.jpg').write_bytes(b'private image')
            with self.assertRaises(ValueError):
                bench.fixture_bytes(directory)

    def test_sanitization_omits_model_strings_and_arbitrary_metadata(self):
        body = bench.request_body(bench.fixture_bytes(KIT/'fixtures'), 'v2_legacy')
        original = response(body)
        original['raw'] = 'PRIVATE RAW'
        row = bench.sanitize_response(original, .02)
        self.assertNotIn('PRIVATE', json.dumps(row))
        self.assertEqual(row['issue_count'], 1)
        self.assertAlmostEqual(row['outside_server_s'], .007)
        self.assertNotIn('request_id', row)

    def test_transport_disables_proxy_redirect_and_validates_response(self):
        body = bench.request_body(bench.fixture_bytes(KIT/'fixtures'), 'v2_legacy')
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(200, json=response(body))
        actual = httpx.Client(transport=httpx.MockTransport(handler), trust_env=False, follow_redirects=False)
        with patch.object(bench.httpx, 'Client', return_value=actual) as factory:
            row = bench.run_http('http://127.0.0.1:18770/v1/benchmark', {'Authorization': 'Bearer test'}, body)
        factory.assert_called_once_with(timeout=90, follow_redirects=False, trust_env=False)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].headers['Authorization'], 'Bearer test')
        self.assertEqual(row['input_tokens'], 1299)
        self.assertNotIn('PRIVATE', json.dumps(row))

    def test_redirect_not_followed_or_persisted(self):
        body = bench.request_body(bench.fixture_bytes(KIT/'fixtures'), 'v2_legacy')
        seen = []
        def handler(request):
            seen.append(request)
            return httpx.Response(302, headers={'location': 'https://example.test/private'})
        actual = httpx.Client(transport=httpx.MockTransport(handler), trust_env=False, follow_redirects=False)
        with patch.object(bench.httpx, 'Client', return_value=actual):
            with self.assertRaises(httpx.HTTPStatusError):
                bench.run_http('http://127.0.0.1:18770/v1/benchmark', {'Authorization': 'Bearer test'}, body)
        self.assertEqual(len(seen), 1)


if __name__ == '__main__':
    unittest.main()
