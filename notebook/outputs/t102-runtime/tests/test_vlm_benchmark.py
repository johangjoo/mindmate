import asyncio
import base64
import hashlib
from contextlib import nullcontext
import io
import json
import math
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

# Keep the application and the GPU server's proactive packages separate.
T079 = Path(__file__).resolve().parents[2]/'t079'
sys.path.insert(0, str(T079/'code'))
from local_server import verified_snapshot

verified_snapshot(T079/'kit/snapshot')
from proactive.benchmark_protocol import parse_v1, parse_v2_legacy, validate_benchmark_request
from proactive.vlm_benchmark import BenchmarkRunner, GenerateProbe, LEGACY_YSI_REF
from proactive.vlm_server import QwenBackend, create_app
from proactive.ysi_intent import INTENT_PROMPT
from proactive.ysi_score import (
    SCORE_INTENT_PROMPT, SCORE_PROMPT_SHA256, SCORE_YSI_REF,
    SCORE_35_PROMPT, SCORE_35_PROMPT_SHA256, SCORE_35_YSI_REF,
)


def v1_prediction(**changes):
    value = dict(scene='Person resting on sofa', visible_actions=['resting'], rest_evidence=['supported posture'],
                 work_evidence=[], rest_candidate=True, ambiguous=False, person_present=True, person_count=1)
    return dict(value, **changes)


def focus_prediction(**changes):
    return dict(past='relaxed posture', now='resting on sofa', intent='RESTING', attention='CASUAL',
                decision='ASK_PERMISSION', reason='relaxed posture away from tools', **changes)


def legacy_prediction(**changes):
    value = dict(past='hands release book', now='resting with hands free', intent='TAKING_BREAK',
                 decision='ASK_PERMISSION', reason='hands free supported posture')
    return dict(value, **changes)


def frame_payload(variant='j'):
    image = Image.new('RGB', (64, 48), '#808080')
    stream = io.BytesIO()
    image.save(stream, format='JPEG')
    image.close()
    jpeg = base64.b64encode(stream.getvalue()).decode()
    now = time.time()
    return dict(request_id='test-request', variant=variant,
                frames=[dict(timestamp=now+offset, jpeg=jpeg) for offset in ((0,) if variant == 'v1' else (-10, -5, 0))])


class ContractTests(unittest.TestCase):
    def test_triplet_tolerance_matches_notebook_first_capture_anchor(self):
        for variant in ('v2', 'j', 'v2_legacy', 'v3', 'v3_5'):
            p = frame_payload(variant)
            first = p['frames'][0]['timestamp']
            p['frames'][1]['timestamp'] = first + 4.8
            p['frames'][2]['timestamp'] = first + 10.2
            self.assertEqual(validate_benchmark_request(p)[0], variant)
            p['frames'][1]['timestamp'] = first + 4.7
            with self.assertRaises(ValueError):
                validate_benchmark_request(p)

    def test_exact_counts_timestamps_and_no_extra_endpoint_controls(self):
        for variant in ('v1', 'v2', 'j', 'v2_legacy', 'v3', 'v3_5'):
            p = frame_payload(variant)
            self.assertEqual(validate_benchmark_request(p)[0], variant)
            p['frames'].append(dict(p['frames'][-1]))
            with self.assertRaises(ValueError):
                validate_benchmark_request(p)
        for changes in ({'variant': 'external'}, {'url': 'http://other'}, {'frames': None}):
            with self.assertRaises(ValueError):
                validate_benchmark_request(dict(frame_payload(), **changes))
        for timestamp in (True, float('nan'), float('inf')):
            p = frame_payload('v1')
            p['frames'][0]['timestamp'] = timestamp
            with self.assertRaises(ValueError):
                validate_benchmark_request(p)
        p = frame_payload('v2')
        p['frames'][1]['timestamp'] += 2
        with self.assertRaises(ValueError):
            validate_benchmark_request(p)

    def test_v1_single_photo_positive_rest_and_invalid_is_not_false_prediction(self):
        self.assertTrue(parse_v1(json.dumps(v1_prediction()))[1])
        for changes in ({'ambiguous': True}, {'work_evidence': ['writing']}, {'rest_evidence': []},
                        {'person_count': 0, 'person_present': False}, {'person_count': 2}):
            self.assertFalse(parse_v1(json.dumps(v1_prediction(**changes)))[1])
        for changes in ({'person_count': True}, {'person_present': False}, {'ambiguous': 'false'}):
            with self.assertRaises(ValueError):
                parse_v1(json.dumps(v1_prediction(**changes)))
        with self.assertRaises(ValueError):
            parse_v1('{"scene":"a","scene":"b"}')

    def test_legacy_pins_original_prompt_and_requires_exact_five_fields(self):
        self.assertEqual(len(INTENT_PROMPT), 2525)
        self.assertEqual(hashlib.sha256(INTENT_PROMPT.encode('utf-8')).hexdigest(),
                         '00a57a106432d98ff2b3a5bcec86bda01c24baa03911de893c130b24bd97048a')
        bad = [dict(legacy_prediction(), attention='CASUAL'),
               dict(legacy_prediction(), person_count=1), [], None,
               {k: v for k, v in legacy_prediction().items() if k != 'reason'},
               legacy_prediction(intent='NOT_AN_INTENT'), legacy_prediction(decision=True),
               legacy_prediction(now=' '), legacy_prediction(reason=7),
               legacy_prediction(past='x'*501)]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_v2_legacy(json.dumps(value))
        for raw in ('{} trailing', '```json\n{}\n```', '{"now":"one","now":"two"}', 'x'*16001, None):
            with self.subTest(raw=str(raw)[:50]), self.assertRaises(ValueError):
                parse_v2_legacy(raw)

    def test_legacy_bridge_policy_preserves_observation_and_model_decision(self):
        for intent in ('TAKING_BREAK', 'RESTING', 'CONTINUING_ACTIVITY',
                       'RESUMING_ACTIVITY', 'UNKNOWN', 'ENDING_ACTIVITY'):
            for decision in ('ASK_PERMISSION', 'WAIT'):
                value = legacy_prediction(intent=intent, decision=decision, now='  hands free  ')
                with self.subTest(intent=intent, decision=decision):
                    prediction, allowed, issues = parse_v2_legacy(json.dumps(value))
                    self.assertEqual(prediction, value)
                    self.assertEqual(allowed, decision == 'ASK_PERMISSION' and intent in ('RESTING', 'TAKING_BREAK'))
        for field, length in [('past', 9), ('now', 9), ('reason', 11)]:
            value = legacy_prediction(**{field: ' '.join(['word']*length)})
            prediction, allowed, issues = parse_v2_legacy(json.dumps(value))
            self.assertFalse(allowed)
            self.assertIn('length_contract', issues)
            self.assertEqual(prediction, value)


class FakeInputs(dict):
    def to(self, device):
        return self


class FakeOutput:
    def __init__(self, count):
        self.shape = (1, count)

    def __getitem__(self, key):
        return list(range(self.shape[-1]-key[1].start))


class FakeProcessor:
    def __init__(self, prediction):
        self.prediction = prediction
        self.messages = None

    def apply_chat_template(self, messages, **kwargs):
        self.messages = messages
        return 'template'

    def __call__(self, **kwargs):
        self.images = kwargs['images']
        return FakeInputs(input_ids=SimpleNamespace(shape=(1, 8)))

    def decode(self, generated, **kwargs):
        return self.prediction if isinstance(self.prediction, str) else json.dumps(self.prediction)


class FakeModel:
    def __init__(self, output_tokens=20):
        self.output_tokens = output_tokens
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        return FakeOutput(kwargs['input_ids'].shape[-1]+self.output_tokens)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.torch = SimpleNamespace(cuda=SimpleNamespace(synchronize=lambda: self.events.append('sync')),
                                     inference_mode=nullcontext)
        self.modules = patch.dict('sys.modules', {'torch': self.torch})
        self.modules.start()

    def tearDown(self):
        self.modules.stop()

    def backend(self, prediction, output_tokens=20):
        backend = QwenBackend('unused-local-path')
        backend.model, backend.processor = FakeModel(output_tokens), FakeProcessor(prediction)
        return backend

    def test_generation_s_synchronizes_and_excludes_preprocessing(self):
        model = FakeModel()
        original = model.generate
        def generate(**kwargs):
            self.events.append('generate')
            return original(**kwargs)
        model.generate = generate
        metrics = {}
        clock = iter([12.0, 18.0]).__next__
        GenerateProbe(model, metrics, 2.0, clock=clock).generate(input_ids=SimpleNamespace(shape=(1, 8)))
        self.assertEqual(self.events, ['sync', 'generate', 'sync'])
        self.assertEqual(metrics['generation_s'], 6)
        self.assertEqual(metrics['preprocess_s'], 10)
        self.assertEqual(metrics['output_tokens'], 20)

    def test_j_calls_original_prompt_and_leaves_shared_backend_unwrapped(self):
        backend = self.backend(focus_prediction(person_count=1))
        model, processor = backend.model, backend.processor
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        result = BenchmarkRunner(backend).infer('j', frames)
        self.assertTrue(result['valid'])
        self.assertTrue(result['allowed'])
        self.assertIs(backend.model, model)
        self.assertIs(backend.processor, processor)
        self.assertIn('exactly eight fields', processor.messages[0]['content'])
        self.assertIn('concise Korean', processor.messages[0]['content'])
        self.assertEqual(model.calls[0]['max_new_tokens'], 192)
        self.assertGreaterEqual(result['generation_s'], 0)
        self.assertFalse(result['reminder_enabled'])

    def test_invalid_j_preserves_measured_time_and_does_not_invent_blocked_verdict(self):
        for raw, count, error in [('not json', 20, 'invalid_model_output'),
                                  (json.dumps(focus_prediction(person_count=1)), 192, 'output_limit')]:
            result = BenchmarkRunner(self.backend(raw, count)).infer('j', [dict(image=object(), timestamp=t) for t in (1, 6, 11)])
            self.assertFalse(result['valid'])
            self.assertIsNone(result['allowed'])
            self.assertEqual(result['error'], error)
            self.assertIsNotNone(result['generation_s'])

    def test_v1_one_image_english_and_v2_original_timestamp_template(self):
        backend = self.backend(v1_prediction())
        runner = BenchmarkRunner(backend)
        runner.processors['v1'] = backend.processor
        result = runner.infer('v1', [dict(image=object(), timestamp=11)])
        self.assertTrue(result['allowed'])
        self.assertEqual(len(backend.processor.images), 1)
        self.assertIn('short English', backend.processor.messages[0]['content'][1]['text'])
        self.assertEqual(backend.model.calls[-1]['max_new_tokens'], 256)
        backend.processor.prediction = focus_prediction()
        result = runner.infer('v2', [dict(image=object(), timestamp=t) for t in (1, 6, 11)])
        self.assertTrue(result['allowed'])
        self.assertEqual(result['run_index'], 2)
        self.assertEqual(backend.model.calls[-1]['max_new_tokens'], 160)
        self.assertIn('relative_to_T=-10.000s', backend.processor.messages[1]['content'][0]['text'])

    def test_legacy_one_generate_same_v2_settings_with_pinned_source_metadata(self):
        backend = self.backend(legacy_prediction())
        runner = BenchmarkRunner(backend)
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        result = runner.infer('v2_legacy', frames)
        self.assertTrue(result['valid'])
        self.assertTrue(result['allowed'])
        self.assertEqual(result['prediction'], legacy_prediction())
        self.assertEqual(result['now'], legacy_prediction()['now'])
        self.assertEqual(backend.processor.messages[0]['content'], INTENT_PROMPT)
        self.assertEqual(len(backend.processor.images), 3)
        self.assertEqual(len(backend.model.calls), 1)
        self.assertEqual(backend.model.calls[0]['max_new_tokens'], 160)
        self.assertEqual(backend.model.calls[0]['repetition_penalty'], 1.1)
        self.assertIs(backend.model.calls[0]['do_sample'], False)
        self.assertEqual(runner.processors, {})  # Same base processor as V2.
        self.assertEqual(result['ysi_ref'], LEGACY_YSI_REF)
        self.assertEqual(result['ysi_ref'], '6ef65674de00b138c2968648a9faf32037b694fa')
        self.assertEqual(result['prompt_sha256'], '00a57a106432d98ff2b3a5bcec86bda01c24baa03911de893c130b24bd97048a')
        self.assertEqual(result['config']['prompt_id'], 'ysi-v2-rest-legacy')
        self.assertEqual(result['config']['prompt_hash_scope'], 'system_prompt_utf8')
        self.assertEqual(result['config']['max_pixels'], 262144)
        self.assertEqual(result['config']['min_pixels'], 4096)
        self.assertFalse(result['reminder_enabled'])
        digest = result['request_prompt_sha256']
        backend.processor.prediction = focus_prediction()
        current = runner.infer('v2', frames)
        self.assertNotEqual(current['prompt_sha256'], result['prompt_sha256'])
        self.assertNotIn('request_prompt_sha256', current)
        self.assertNotIn('issues', current)
        backend.processor.prediction = legacy_prediction()
        shifted = runner.infer('v2_legacy', [dict(f, timestamp=f['timestamp']+1) for f in frames])
        self.assertEqual(shifted['prompt_sha256'], result['prompt_sha256'])
        self.assertNotEqual(shifted['request_prompt_sha256'], digest)

    def test_legacy_bad_output_is_error_but_review_issue_is_a_preserved_verdict(self):
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        for value, count, error in [(focus_prediction(), 20, 'invalid_model_output'),
                                    ('not JSON', 20, 'invalid_model_output'),
                                    (legacy_prediction(), 160, 'output_limit')]:
            result = BenchmarkRunner(self.backend(value, count)).infer('v2_legacy', frames)
            self.assertFalse(result['valid'])
            self.assertIsNone(result['allowed'])
            self.assertIsNone(result['prediction'])
            self.assertEqual(result['error'], error)
            self.assertIsNotNone(result['generation_s'])
        value = legacy_prediction(intent='CONTINUING_ACTIVITY')
        result = BenchmarkRunner(self.backend(value)).infer('v2_legacy', frames)
        self.assertTrue(result['valid'])
        self.assertFalse(result['allowed'])
        self.assertIsNone(result['error'])
        self.assertEqual(result['prediction'], value)
        self.assertIn('review_engaged_ask', result['issues'])

    def test_legacy_failure_before_messages_preserves_fixed_hash_and_null_measurements(self):
        backend = self.backend(legacy_prediction())
        with patch('proactive.vlm_benchmark.ProcessorProbe.apply_chat_template', side_effect=RuntimeError('template failed')):
            result = BenchmarkRunner(backend).infer('v2_legacy',
                [dict(image=object(), timestamp=t) for t in (1, 6, 11)])
        self.assertFalse(result['valid'])
        self.assertIsNone(result['allowed'])
        self.assertEqual(result['error'], 'inference_error')
        self.assertIsNone(result['generation_s'])
        self.assertIsNone(result['request_prompt_sha256'])
        self.assertEqual(result['prompt_sha256'], '00a57a106432d98ff2b3a5bcec86bda01c24baa03911de893c130b24bd97048a')
        self.assertEqual(result['issues'], [])
        self.assertFalse(backend.model.calls)

    def test_v3_one_generate_has_original_score_prompt_and_no_person_count(self):
        prediction = dict(focus_prediction(), score=.72, decision='WAIT')
        backend = self.backend(prediction)
        runner = BenchmarkRunner(backend)
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        result = runner.infer('v3', frames)
        self.assertTrue(result['valid'])
        self.assertTrue(result['allowed'])  # Only CASUAL candidate, not threshold permission.
        self.assertEqual(result['config']['verdict_basis'], 'score_candidate_requires_threshold')
        self.assertEqual(result['prediction'], prediction)
        self.assertEqual(result['score'], .72)
        self.assertEqual(result['raw_decision'], 'WAIT')
        self.assertEqual(json.loads(result['raw']), prediction)
        self.assertNotIn('person_count', result['prediction'])
        self.assertEqual(backend.processor.messages[0]['content'], SCORE_INTENT_PROMPT)
        self.assertEqual(len(backend.processor.images), 3)
        self.assertEqual(len(backend.model.calls), 1)
        self.assertEqual(backend.model.calls[0]['max_new_tokens'], 160)
        self.assertEqual(backend.model.calls[0]['repetition_penalty'], 1.1)
        self.assertFalse(backend.model.calls[0]['do_sample'])
        self.assertEqual(result['config']['min_pixels'], 4096)
        self.assertEqual(result['config']['max_pixels'], 262144)
        self.assertEqual(result['ysi_ref'], SCORE_YSI_REF)
        self.assertEqual(result['prompt_sha256'], SCORE_PROMPT_SHA256)
        self.assertFalse(result['reminder_enabled'])
        self.assertEqual(runner.processors, {})
        digest = result['request_prompt_sha256']
        shifted = runner.infer('v3', [dict(f, timestamp=f['timestamp']+1) for f in frames])
        self.assertEqual(shifted['prompt_sha256'], result['prompt_sha256'])
        self.assertNotEqual(shifted['request_prompt_sha256'], digest)

    def test_v35_switch_keeps_v3_contract_but_changes_prompt_and_provenance(self):
        prediction = dict(focus_prediction(), score=.55, decision='WAIT')
        backend = self.backend(prediction)
        runner = BenchmarkRunner(backend)
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        v3 = runner.infer('v3', frames)
        user_message = backend.processor.messages[1]
        v35 = runner.infer('v3_5', frames)
        self.assertEqual(backend.processor.messages[0], dict(role='system', content=SCORE_35_PROMPT))
        self.assertEqual(backend.processor.messages[1], user_message)
        self.assertEqual(backend.processor.images, [frame['image'] for frame in frames])
        self.assertEqual(len(backend.model.calls), 2)
        self.assertEqual(backend.model.calls[0], backend.model.calls[1])
        self.assertEqual(v35['config'], dict(v3['config'], prompt_id='ysi-v3.5-leisure'))
        self.assertEqual(v35['ysi_ref'], '6454347d84674feaa2f226652a961eee27f11bb3')
        self.assertEqual(v35['ysi_ref'], SCORE_35_YSI_REF)
        self.assertEqual(v35['prompt_sha256'], hashlib.sha256(SCORE_35_PROMPT.encode('utf-8')).hexdigest())
        self.assertEqual(v35['prompt_sha256'], '08cfac49dae3250d3bf82004093c3be70a3f34a8d3d22c033ad2105d4d07bcac')
        self.assertEqual(v35['prompt_sha256'], SCORE_35_PROMPT_SHA256)
        self.assertNotEqual(v35['prompt_sha256'], v3['prompt_sha256'])
        self.assertNotEqual(v35['request_prompt_sha256'], v3['request_prompt_sha256'])
        self.assertTrue(v35['allowed'])  # Candidate only. A server .70 gate would be wrong.
        self.assertEqual(v35['prediction'], prediction)
        for key in ('valid', 'allowed', 'raw', 'raw_decision', 'score', 'issues', 'reminder_enabled'):
            self.assertEqual(v35[key], v3[key])
        again = runner.infer('v3', frames)
        self.assertEqual(backend.processor.messages[0]['content'], SCORE_INTENT_PROMPT)
        self.assertEqual(again['request_prompt_sha256'], v3['request_prompt_sha256'])

    def test_v35_local_http_exact_prompt_invalid_and_blocked_outputs(self):
        backend = self.backend(dict(focus_prediction(), score=.99, attention='FOCUSED'))
        token = 't'*32
        with TestClient(create_app(token, backend)) as client:
            for changes, valid, issue in [
                ({'attention': 'FOCUSED'}, True, 'review_attention_ask'),
                ({'now': ' '.join(['word']*9)}, True, 'length_contract'),
                ({'score': True}, False, None),
                ({'score': '0.8'}, False, None),
            ]:
                prediction = dict(focus_prediction(), score=.99)
                prediction.update(changes)
                backend.processor.prediction = prediction
                response = client.post('/v1/benchmark', headers={'Authorization': 'Bearer '+token},
                                       json=frame_payload('v3_5'))
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result['variant'], 'v3_5')
                self.assertEqual(result['frame_count'], 3)
                self.assertEqual(result['valid'], valid)
                self.assertIs(result['allowed'], False if valid else None)
                self.assertEqual(result['prediction'], prediction if valid else None)
                self.assertEqual(json.loads(result['raw']), prediction)
                self.assertEqual(result['prompt_sha256'], SCORE_35_PROMPT_SHA256)
                if issue:
                    self.assertIn(issue, result['issues'])
        self.assertEqual(len(backend.model.calls), 4)

    def test_v3_invalid_output_clears_candidate_and_does_not_reuse_prior_score(self):
        valid = dict(focus_prediction(), score=.72)
        backend = self.backend(valid)
        runner = BenchmarkRunner(backend)
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        self.assertTrue(runner.infer('v3', frames)['valid'])
        for value, count, error in [(focus_prediction(), 20, 'invalid_model_output'),
                                    (dict(valid, score='0.9'), 20, 'invalid_model_output'),
                                    ('not JSON', 20, 'invalid_model_output'),
                                    (valid, 160, 'output_limit')]:
            backend.processor.prediction = value
            backend.model.output_tokens = count
            result = runner.infer('v3', frames)
            self.assertFalse(result['valid'])
            self.assertIsNone(result['allowed'])
            self.assertIsNone(result['prediction'])
            self.assertIsNone(result['score'])
            self.assertIsNone(result['raw_decision'])
            self.assertEqual(result['error'], error)
            self.assertEqual(result['raw'] if isinstance(value, str) else json.loads(result['raw']), value)
            self.assertIsNotNone(result['generation_s'])
            self.assertEqual(result['prompt_sha256'], SCORE_PROMPT_SHA256)

    def test_v3_length_is_visible_but_blocked_and_template_failure_has_fixed_provenance(self):
        value = dict(focus_prediction(), score=1, now=' '.join(['word']*9))
        backend = self.backend(value)
        frames = [dict(image=object(), timestamp=t) for t in (1, 6, 11)]
        result = BenchmarkRunner(backend).infer('v3', frames)
        self.assertTrue(result['valid'])
        self.assertFalse(result['allowed'])
        self.assertEqual(result['prediction'], value)
        self.assertIn('length_contract', result['issues'])
        with patch('proactive.vlm_benchmark.ProcessorProbe.apply_chat_template', side_effect=RuntimeError('fixture')):
            result = BenchmarkRunner(backend).infer('v3', frames)
        self.assertFalse(result['valid'])
        self.assertIsNone(result['allowed'])
        self.assertIsNone(result['raw'])
        self.assertIsNone(result['score'])
        self.assertIsNone(result['request_prompt_sha256'])
        self.assertEqual(result['prompt_sha256'], SCORE_PROMPT_SHA256)
        self.assertEqual(result['ysi_ref'], SCORE_YSI_REF)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.entered, self.release = threading.Event(), threading.Event()
        self.release.set()
        def infer(variant, frames):
            self.calls.append((variant, len(frames)))
            self.entered.set()
            self.release.wait(5)
            return dict(valid=True, allowed=False, now='No person visible', prediction={}, error=None,
                        generation_s=.1, reminder_enabled=False)
        self.backend = SimpleNamespace(infer=lambda frames: focus_prediction(person_count=1))
        self.app = create_app('a'*32, self.backend, benchmark_runner=SimpleNamespace(infer=infer))
        self.client = TestClient(self.app).__enter__()
        self.headers = {'Authorization': 'Bearer '+'a'*32}

    def tearDown(self):
        self.release.set()
        self.client.__exit__(None, None, None)

    def test_auth_frames_and_staleness_are_checked_before_inference(self):
        self.assertEqual(self.client.post('/v1/benchmark', json=frame_payload('v1')).status_code, 401)
        for variant in ('v1', 'v2', 'j', 'v2_legacy', 'v3', 'v3_5'):
            r = self.client.post('/v1/benchmark', headers=self.headers, json=frame_payload(variant))
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()['frame_count'], 1 if variant == 'v1' else 3)
            self.assertEqual(r.json()['variant'], variant)
            self.assertGreaterEqual(r.json()['server_s'], r.json()['decode_s'])
        count = len(self.calls)
        for malformed in ('not base64', base64.b64encode(b'not an image').decode()):
            p = frame_payload('v1'); p['frames'][0]['jpeg'] = malformed
            self.assertEqual(self.client.post('/v1/benchmark', headers=self.headers, json=p).status_code, 422)
        p = frame_payload('v1'); p['frames'][0]['timestamp'] -= 30
        self.assertEqual(self.client.post('/v1/benchmark', headers=self.headers, json=p).status_code, 422)
        self.assertEqual(len(self.calls), count)

    def test_test_route_and_normal_route_share_single_flight(self):
        self.release.clear()
        result = []
        thread = threading.Thread(target=lambda: result.append(self.client.post('/v1/benchmark', headers=self.headers, json=frame_payload('v1'))))
        thread.start()
        try:
            self.assertTrue(self.entered.wait(2))
            p = frame_payload('j'); p.pop('variant')
            self.assertEqual(self.client.post('/v1/intent', headers=self.headers, json=p).status_code, 503)
            self.assertEqual(self.client.post('/v1/benchmark', headers=self.headers, json=frame_payload('v2')).status_code, 503)
            self.assertEqual(self.client.post('/v1/benchmark', headers=self.headers, json=frame_payload('v2_legacy')).status_code, 503)
        finally:
            self.release.set(); thread.join(5)
        self.assertEqual(result[0].status_code, 200)
        self.assertEqual(self.client.post('/v1/benchmark', headers=self.headers, json=frame_payload('v2')).status_code, 200)


if __name__ == '__main__':
    unittest.main()
