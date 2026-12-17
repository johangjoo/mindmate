import asyncio
import json
import threading
import unittest
import httpx
from unittest.mock import patch
from uuid import UUID

from pc_test_app.benchmark_client import BenchmarkClient, validate_response, request


def response(body):
    value = dict(schema=1, request_id=body['request_id'], variant=body['variant'],
                observed_at=body['frames'][-1]['timestamp'], frame_count=len(body['frames']),
                valid=True, allowed=True, now='reading a book', prediction={'action': 'reading'},
                error=None, generation_s=1.2, preprocess_s=.2, postprocess_s=.1,
                setup_s=0, decode_s=.1, server_s=1.6, input_tokens=200, output_tokens=30,
                run_index=1, server_instance='mock-instance', model_loaded_for_request=False,
                config=dict(prompt_id='mock-v1', language='en', max_pixels=250000,
                            max_new_tokens=512, verdict_basis='single-shot'),
                ysi_ref='mock-ref', reminder_enabled=False, prompt_sha256='a'*64)
    return v3_response(body, base=value) if body['variant'] in ('v3', 'v3_5') else value


def v3_prediction(**changes):
    return dict(past='browsing phone casually', now='resting on sofa', intent='RESTING',
                attention='CASUAL', decision='WAIT', reason='supported posture away from tools', score=.72) | changes


def v3_response(body, *, prediction=None, base=None):
    from proactive.ysi_score import SCORE_PROMPT_SHA256, SCORE_YSI_REF, parse_v3
    if base is None:
        base = response(dict(body, variant='v2_legacy'))
        base['variant'] = body['variant']
    prediction = v3_prediction() if prediction is None else prediction
    raw = json.dumps(prediction, ensure_ascii=False, indent=2)
    _, candidate, issues = parse_v3(raw)
    base.update(prediction=prediction, raw=raw, now=prediction['now'], score=prediction['score'],
                raw_decision=prediction['decision'], allowed=candidate, issues=issues,
                prompt_sha256=SCORE_PROMPT_SHA256, ysi_ref=SCORE_YSI_REF,
                request_prompt_sha256='b'*64,
                config=dict(prompt_id='ysi-v3-score-original', language='en', min_pixels=4096,
                            max_pixels=262144, max_new_tokens=160,
                            verdict_basis='score_candidate_requires_threshold',
                            prompt_hash_scope='system_prompt_utf8'))
    if body['variant'] == 'v3_5':
        base['config']['prompt_id'] = 'ysi-v3.5-leisure'
        base['ysi_ref'] = '6454347d84674feaa2f226652a961eee27f11bb3'
        base['prompt_sha256'] = '08cfac49dae3250d3bf82004093c3be70a3f34a8d3d22c033ad2105d4d07bcac'
    return base


class BenchmarkClientTests(unittest.IsolatedAsyncioTestCase):
    def test_http_transport_rejects_duplicate_keys_at_every_depth(self):
        duplicate_responses = (
            b'{"valid":true,"valid":false}',
            b'{"prediction":{"score":0.4,"score":0.9}}',
            b'{"config":{"verdict_basis":"a","verdict_basis":"b"}}',
            b'{"extra":[{"nested":1,"nested":2}]}',
        )
        for content in duplicate_responses:
            with self.subTest(content=content):
                def handler(req):
                    return httpx.Response(200, content=content)
                client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
                with patch('pc_test_app.benchmark_client.httpx.Client', return_value=client):
                    with self.assertRaisesRegex(ValueError, 'duplicate_key'):
                        request('https://example.test', {'X-API-Key': 'test'}, 'POST', {}, 90)

    def test_httpx_transport_auth_json_size_and_no_redirect(self):
        for status, content in [(200, b'{"ok":true}'), (302, b''), (200, b'x'*(2*1024*1024+1))]:
            seen = []
            def handler(req):
                seen.append(req)
                return httpx.Response(status, content=content, headers={'location': 'https://other.test/'})
            client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
            with patch('pc_test_app.benchmark_client.httpx.Client', return_value=client):
                if status == 302:
                    with self.assertRaises(httpx.HTTPStatusError):
                        request('https://example.test', {'X-API-Key': 'test'}, 'POST', {'x': 1}, 90)
                elif len(content) > 2*1024*1024:
                    with self.assertRaises(ValueError):
                        request('https://example.test', {'X-API-Key': 'test'}, 'POST', {'x': 1}, 90)
                else:
                    self.assertEqual(request('https://example.test', {'X-API-Key': 'test'}, 'POST', {'x': 1}, 90), {'ok': True})
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0].headers['X-API-Key'], 'test')
            self.assertEqual(seen[0].headers['Content-Type'], 'application/json')

    def client(self):
        return BenchmarkClient('https://example.test/api', 'user/name', 'test-key')

    async def test_exact_request_contract_and_six_variants(self):
        for variant in ('v1', 'v2', 'v2_legacy', 'j', 'v3', 'v3_5'):
            frames = [dict(timestamp=1000+i*5, jpeg='base64', captured_at=i, signature=[1])
                      for i in range(1 if variant == 'v1' else 3)]
            def transport(url, headers, method, body, timeout):
                self.assertEqual(url, 'https://example.test/api/users/user%2Fname/inference/vlm/v1/benchmark')
                self.assertEqual(headers, {'X-API-Key': 'test-key'})
                self.assertEqual((method, timeout), ('POST', 90))
                self.assertEqual(set(body), {'request_id', 'variant', 'frames'})
                self.assertEqual(str(UUID(body['request_id'])), body['request_id'])
                self.assertEqual(body['variant'], variant)
                self.assertEqual(len(body['frames']), 1 if variant == 'v1' else 3)
                self.assertTrue(all(set(f) == {'timestamp', 'jpeg'} for f in body['frames']))
                return response(body)
            with patch('pc_test_app.benchmark_client.request', side_effect=transport):
                result = await self.client().infer(frames, variant)
            self.assertEqual(result['variant'], variant)
            self.assertEqual(result['generation_s'], 1.2)
            if variant in ('v3', 'v3_5'):
                self.assertEqual(result['score'], .72)
                self.assertEqual(result['raw_decision'], 'WAIT')
            else:
                self.assertNotIn('request_prompt_sha256', result)
                self.assertNotIn('issues', result)

    def test_ysi_versions_reject_each_others_prompt_identity_and_require_raw_score_fields(self):
        frames = [dict(timestamp=1000+i*5, jpeg='x') for i in range(3)]
        for variant, other in [('v3', 'v3_5'), ('v3_5', 'v3')]:
            body = dict(request_id='correlation', variant=variant, frames=frames)
            original = v3_response(body)
            different = v3_response(dict(body, variant=other))
            for field in ('variant', 'ysi_ref', 'prompt_sha256', 'config'):
                with self.subTest(variant=variant, field=field), self.assertRaises(ValueError):
                    validate_response(dict(original, **{field: different[field]}), 'correlation', variant, frames)
            for field in ('raw', 'raw_decision', 'score', 'issues', 'request_prompt_sha256'):
                incomplete = original.copy()
                del incomplete[field]
                with self.subTest(variant=variant, missing=field), self.assertRaises(ValueError):
                    validate_response(incomplete, 'correlation', variant, frames)
            invalid = dict(original, valid=False, allowed=None, error='invalid_model_output',
                           now='', prediction=None, score=None, raw_decision=None, raw='{',
                           issues=[], request_prompt_sha256=None)
            self.assertEqual(validate_response(invalid, 'correlation', variant, frames), invalid)
            with self.assertRaises(ValueError):
                validate_response(dict(invalid, prompt_sha256=different['prompt_sha256']),
                                  'correlation', variant, frames)

    def test_v3_exact_original_prediction_raw_and_candidate_are_preserved(self):
        frames = [dict(timestamp=1000+i*5, jpeg='x') for i in range(3)]
        body = dict(request_id='correlation', variant='v3', frames=frames)
        for score in (0, .55, .70, .85, 1):
            prediction = v3_prediction(score=score, now='  resting on sofa\n  ')
            data = v3_response(body, prediction=prediction)
            actual = validate_response(data, 'correlation', 'v3', frames)
            self.assertEqual(actual, data)
            self.assertIs(actual['prediction'], prediction)
            self.assertTrue(actual['allowed'])  # No local threshold or WAIT veto in transport.
            self.assertEqual(actual['raw_decision'], 'WAIT')
            self.assertEqual(actual['raw'], data['raw'])
        for attention in ('FOCUSED', 'UNKNOWN'):
            data = v3_response(body, prediction=v3_prediction(attention=attention, score=1))
            self.assertFalse(validate_response(data, 'correlation', 'v3', frames)['allowed'])
        for field, limit in (('past', 8), ('now', 8), ('reason', 10)):
            data = v3_response(body, prediction=v3_prediction(**{field: ' '.join(['word']*(limit+1))}))
            actual = validate_response(data, 'correlation', 'v3', frames)
            self.assertFalse(actual['allowed'])
            self.assertEqual(actual['prediction'], data['prediction'])
            self.assertIn('length_contract', actual['issues'])

    def test_v3_rejects_wrong_scores_exact_fields_enums_and_duplicate_model_raw(self):
        frames = [dict(timestamp=1000+i*5, jpeg='x') for i in range(3)]
        body = dict(request_id='correlation', variant='v3', frames=frames)
        bad_scores = (True, False, None, '0.72', [], {}, float('nan'), float('inf'), -float('inf'), -.01, 1.01, 10**1000)
        for score in bad_scores:
            for location in ('raw', 'prediction', 'score'):
                data = v3_response(body)
                if location == 'raw':
                    data['raw'] = json.dumps(v3_prediction(score=score))
                elif location == 'prediction':
                    data['prediction']['score'] = score
                else:
                    data['score'] = score
                with self.subTest(score_type=type(score).__name__, location=location), self.assertRaises(ValueError):
                    validate_response(data, 'correlation', 'v3', frames)
        for change in (dict(attention='RELAXED'), dict(intent='invalid'), dict(decision='invalid'), dict(person_count=1)):
            data = v3_response(body)
            data['raw'] = json.dumps(v3_prediction(**change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v3', frames)
        for field in v3_prediction():
            data = v3_response(body)
            del data['prediction'][field]
            with self.subTest(missing_prediction=field), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v3', frames)
        data = v3_response(body)
        data['raw'] = data['raw'].rstrip()[:-1]+', "score": 0.9}'
        with self.assertRaises(ValueError):
            validate_response(data, 'correlation', 'v3', frames)

    def test_v3_rejects_inconsistent_metadata_and_diagnostic_copies(self):
        frames = [dict(timestamp=1000+i*5, jpeg='x') for i in range(3)]
        body = dict(request_id='correlation', variant='v3', frames=frames)
        for field, value in [('raw', None), ('now', 'changed observation'), ('score', .71),
                             ('raw_decision', 'ASK_PERMISSION'), ('allowed', False), ('issues', []),
                             ('prompt_sha256', None), ('prompt_sha256', 'a'*64),
                             ('ysi_ref', 'different-source'), ('request_prompt_sha256', None)]:
            data = v3_response(body)
            data[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v3', frames)
        for field in ('raw', 'score', 'raw_decision', 'issues', 'request_prompt_sha256'):
            data = v3_response(body)
            del data[field]
            with self.subTest(missing=field), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v3', frames)
        for field, value in [('prompt_id', 'wrong'), ('language', 'ko'), ('min_pixels', 4096.0),
                             ('max_pixels', 196608), ('max_new_tokens', 192),
                             ('verdict_basis', 'single_triplet_focus'), ('prompt_hash_scope', 'messages')]:
            data = v3_response(body)
            data['config'][field] = value
            with self.subTest(config=field), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v3', frames)

    def test_v3_invalid_model_output_raw_is_preserved_without_reparsing_or_false_verdict(self):
        frames = [dict(timestamp=1000+i*5, jpeg='x') for i in range(3)]
        body = dict(request_id='correlation', variant='v3', frames=frames)
        for raw in (None, '', '  malformed original\n원문  ', '{"score":0.4,"score":0.9}', 'x'*16001):
            for error in ('invalid_model_output', 'output_limit', 'inference_error'):
                data = v3_response(body)
                data.update(valid=False, allowed=None, prediction=None, now='', score=None,
                            raw_decision=None, raw=raw, issues=[], request_prompt_sha256=None, error=error)
                with self.subTest(raw_type=type(raw).__name__, error=error):
                    actual = validate_response(data, 'correlation', 'v3', frames)
                    self.assertEqual(actual, data)
                    self.assertEqual(actual['raw'], raw)
                for field, value in [('score', 0), ('raw_decision', 'WAIT'), ('prediction', v3_prediction()),
                                     ('now', 'invented'), ('raw', {}), ('issues', ['length_contract']),
                                     ('prompt_sha256', None), ('ysi_ref', 'wrong')]:
                    invalid = dict(data, **{field: value})
                    with self.subTest(error=error, field=field), self.assertRaises(ValueError):
                        validate_response(invalid, 'correlation', 'v3', frames)

    async def test_optional_prompt_metadata_preserved_for_success_and_model_error(self):
        frames = [dict(timestamp=t, jpeg='x') for t in (1000, 1005, 1010)]
        for valid in (True, False):
            seen = []
            def transport(url, headers, method, body, timeout):
                data = response(body)
                data['prompt_sha256'] = '00a57a106432d98ff2b3a5bcec86bda01c24baa03911de893c130b24bd97048a'
                data['config']['prompt_hash_scope'] = 'system_prompt_utf8'
                data['request_prompt_sha256'] = 'ABCDEF01'*8
                data['issues'] = [] if valid else ['  Missing decision.\n원문 유지  ']
                if not valid:
                    data.update(valid=False, allowed=None, error='invalid_model_output')
                seen.append(data)
                return data
            with patch('pc_test_app.benchmark_client.request', side_effect=transport):
                result = await self.client().infer(frames, 'v2_legacy')
            self.assertEqual(result, seen[0])
            self.assertEqual(result['config']['prompt_hash_scope'], 'system_prompt_utf8')

    def test_optional_metadata_rejects_bad_types_hashes_and_oversized_issues(self):
        frames = [dict(timestamp=1000, jpeg='x')]
        body = dict(request_id='correlation', variant='v1', frames=frames)
        cases = [('request_prompt_sha256', value) for value in
                 (None, True, 12, '', 'a'*63, 'a'*65, 'g'*64, ' '+('a'*64), ['a'*64])]
        cases += [('issues', value) for value in
                  (None, 'issue', {}, [None], [1], [True], [''], [' \n '],
                   ['x'*2001], ['issue']*65)]
        for key, value in cases:
            data = response(body)
            data[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v1', frames)
        # Each optional field works independently, including the accepted limits.
        for metadata in ({'request_prompt_sha256': 'a'*64}, {'issues': []},
                         {'issues': ['x'*2000]*64}):
            data = dict(response(body), **metadata)
            self.assertEqual(validate_response(data, 'correlation', 'v1', frames), data)

    def test_relay_metadata_is_optional_preserved_and_strictly_validated(self):
        frames = [dict(timestamp=1000, jpeg='x')]
        body = dict(request_id='correlation', variant='v1', frames=frames)
        for metadata in ({}, {'execution_backend': 'notebook'}, {'relay_s': 0},
                         {'execution_backend': 'notebook', 'relay_s': 2.375}):
            for valid in (True, False):
                data = dict(response(body), **metadata)
                if not valid:
                    data.update(valid=False, allowed=None, error='inference_error', prediction=None, now='')
                self.assertEqual(validate_response(data, 'correlation', 'v1', frames), data)
        invalid = [('execution_backend', value) for value in
                   ('pc', 'unknown', '', 'NOTEBOOK', ' notebook', None, True, 1, {}, ['notebook'])]
        invalid += [('relay_s', value) for value in
                    (None, True, '2.3', -1, float('nan'), float('inf'), [], {})]
        for key, value in invalid:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_response(dict(response(body), **{key: value}), 'correlation', 'v1', frames)

    def test_failed_response_preserves_null_request_hash_but_rejects_bad_nonnull_hash(self):
        frames = [dict(timestamp=t, jpeg='x') for t in (1000, 1005, 1010)]
        body = dict(request_id='correlation', variant='v2_legacy', frames=frames)
        digest = '00a57a106432d98ff2b3a5bcec86bda01c24baa03911de893c130b24bd97048a'
        for error in ('invalid_model_output', 'inference_error', 'output_limit'):
            data = response(body)
            data.update(valid=False, allowed=None, now='', prediction=None, error=error,
                        prompt_sha256=digest, request_prompt_sha256=None,
                        issues=['request messages unavailable'])
            data['config']['prompt_hash_scope'] = 'system_prompt_utf8'
            with self.subTest(error=error):
                result = validate_response(data, 'correlation', 'v2_legacy', frames)
                self.assertEqual(result, data)
                self.assertIsNone(result['request_prompt_sha256'])
                self.assertEqual(result['prompt_sha256'], digest)
                for invalid in (False, 123, '', 'a'*63, 'g'*64):
                    with self.subTest(hash=invalid), self.assertRaises(ValueError):
                        validate_response(dict(data, request_prompt_sha256=invalid),
                                          'correlation', 'v2_legacy', frames)

    async def test_valid_false_preserves_known_times_without_false_verdict(self):
        frames = [dict(timestamp=1000, jpeg='base64')]
        for error in ('invalid_model_output', 'output_limit', 'inference_error'):
            def transport(url, headers, method, body, timeout):
                data = response(body)
                data.update(valid=False, allowed=None, now='', prediction=None, error=error,
                            generation_s=None, preprocess_s=None, postprocess_s=None,
                            input_tokens=None, output_tokens=None)
                return data
            with patch('pc_test_app.benchmark_client.request', side_effect=transport):
                result = await self.client().infer(frames, 'v1')
            self.assertIsNone(result['generation_s'])
            self.assertIsNone(result['allowed'])
            self.assertEqual(result['server_s'], 1.6)

    async def test_wrong_count_intervals_variant_timestamp_rejected_before_network(self):
        with patch('pc_test_app.benchmark_client.request') as call:
            for variant, frames in [('v1', []), ('v2', [dict(timestamp=1, jpeg='x')]),
                    ('v2_legacy', [dict(timestamp=1, jpeg='x')]),
                    ('v2_legacy', [dict(timestamp=t, jpeg='x') for t in (1, 6, 11.26)]),
                    ('v3', []), ('v3', [dict(timestamp=1, jpeg='x')]),
                    ('v3', [dict(timestamp=t, jpeg='x') for t in (1, 6, 11.26)]),
                    ('v3_5', [dict(timestamp=1, jpeg='x')]),
                    ('v3_5', [dict(timestamp=t, jpeg='x') for t in (1, 6, 11.26)]),
                    ('x', [dict(timestamp=1, jpeg='x')]), ('v1', [dict(timestamp=True, jpeg='x')]),
                    ('v1', [dict(timestamp=float('inf'), jpeg='x')]),
                    ('v2', [dict(timestamp=t, jpeg='x') for t in (1, 6, 11.26)])]:
                with self.subTest(variant=variant, frames=frames), self.assertRaises(ValueError):
                    await self.client().infer(frames, variant)
            call.assert_not_called()
        with self.assertRaises(ValueError):
            BenchmarkClient('http://example.test', 'user', 'key')

    async def test_capture_tolerance_and_zero_measurements_are_valid(self):
        frames = [dict(timestamp=t, jpeg='x') for t in (1000, 1004.75, 1010.25)]
        def transport(url, headers, method, body, timeout):
            data = response(body)
            data.update(generation_s=0, preprocess_s=0, postprocess_s=0, setup_s=0,
                        decode_s=0, server_s=0, input_tokens=0, output_tokens=0, prompt_sha256=None)
            return data
        with patch('pc_test_app.benchmark_client.request', side_effect=transport):
            result = await self.client().infer(frames, 'j')
        self.assertEqual(result['generation_s'], 0)

    async def test_response_validation_rejects_inconsistent_and_nonfinite_data(self):
        frames = [dict(timestamp=1000, jpeg='x')]
        body = dict(request_id='correlation', variant='v1', frames=frames)
        changes = [('schema', True), ('schema', 2), ('request_id', 'wrong'), ('variant', 'j'),
                   ('observed_at', 1001), ('observed_at', True), ('frame_count', 3), ('frame_count', True),
                   ('valid', 1), ('allowed', 1), ('allowed', None), ('error', 'output_limit'),
                   ('prediction', []), ('prediction', {'n': float('nan')}), ('now', ''),
                   ('generation_s', -1), ('generation_s', True), ('generation_s', '1'),
                   ('server_s', None), ('server_s', float('inf')), ('setup_s', -1),
                   ('decode_s', True), ('preprocess_s', float('nan')), ('postprocess_s', -1),
                   ('input_tokens', 1.5), ('output_tokens', True), ('run_index', 0),
                   ('server_instance', ''), ('model_loaded_for_request', 0),
                   ('reminder_enabled', True), ('prompt_sha256', 'bad'), ('ysi_ref', None)]
        for key, value in changes:
            data = response(body)
            data[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v1', frames)
        for key in response(body):
            data = response(body)
            del data[key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v1', frames)
        for key, value in [('max_pixels', True), ('max_new_tokens', 0), ('prompt_id', ''),
                           ('language', None), ('verdict_basis', [])]:
            data = response(body)
            data['config'][key] = value
            with self.subTest(config=key), self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v1', frames)
        for allowed, error in [(False, 'inference_error'), (None, None), (None, 'unknown')]:
            data = response(body)
            data.update(valid=False, allowed=allowed, error=error)
            with self.assertRaises(ValueError):
                validate_response(data, 'correlation', 'v1', frames)

    async def test_cancellation_keeps_transport_owned_until_thread_finishes(self):
        started, release = threading.Event(), threading.Event()
        def transport(url, headers, method, body, timeout):
            started.set()
            release.wait(3)
            return response(body)
        with patch('pc_test_app.benchmark_client.request', side_effect=transport):
            task = asyncio.create_task(self.client().infer([dict(timestamp=1, jpeg='x')], 'v1'))
            try:
                while not started.is_set():
                    await asyncio.sleep(.005)
                task.cancel()
                await asyncio.sleep(.02)
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task


if __name__ == '__main__':
    unittest.main()
