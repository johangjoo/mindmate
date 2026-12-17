from pathlib import Path
import asyncio
import copy
import json
import os
import sys
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pi_scene import PiBenchmarkClient, PiSceneAnalysis, validate_response
from proactive.pi_judgement import JHJPolicy
from proactive.ysi_score import V35_PROMPT_ID, V35_PROMPT_SHA256, V35_YSI_REF


CONFIG = SimpleNamespace(memory_server_url='https://example.invalid', memory_user_id='user/name',
                         memory_api_key='fake-test-token')


def frames():
    return [dict(captured_at=1 + i * 5, timestamp=1001 + i * 5, jpeg='dGVzdA==') for i in range(3)]


def response(rid='request', *, allowed=True):
    return dict(schema=1, request_id=rid, variant='j', observed_at=1011, frame_count=3,
        valid=True, allowed=allowed, now='휴식 중', prediction={'now': '휴식 중'}, error=None,
        input_tokens=10, output_tokens=20, run_index=1, server_instance='test-instance',
        model_loaded_for_request=False, config=dict(prompt_id='j', language='ko',
            verdict_basis='single_triplet_person_and_focus', max_pixels=262144, max_new_tokens=192),
        ysi_ref='fixed-test-ref', reminder_enabled=False, prompt_sha256='a'*64,
        generation_s=1, preprocess_s=0.1, postprocess_s=0.1, setup_s=0.1, decode_s=0.1,
        server_s=1.5, execution_backend='notebook', relay_s=1.7)


class UI:
    def __init__(self):
        self.state = dict(mode='idle', proactive_frequency='high')
        self.request = False

    def update(self, **changes):
        self.state.update(changes)

    def take_scene_request(self):
        value, self.request = self.request, False
        return value


class Camera:
    def __init__(self):
        self.error = None
        self.frames = []
        self.frame_lock = threading.Lock()


class Client:
    variant = 'j'

    def __init__(self):
        self.calls = []
        self.release = asyncio.Event()
        self.release.set()
        self.error = None

    async def infer(self, photos):
        self.calls.append(copy.deepcopy(photos))
        await self.release.wait()
        if self.error:
            raise self.error
        data = response()
        data['observed_at'] = photos[-1]['timestamp']
        return data


class PolicyTests(unittest.TestCase):
    def test_frequency_and_duplicate_counting_and_reset(self):
        for frequency, required in [('high', 1), ('medium', 2), ('low', 3)]:
            p = JHJPolicy(frequency)
            for number in range(1, required + 1):
                p.record(number, allowed=True)
                p.record(number, allowed=True)
                self.assertEqual(p.streak, number)
            self.assertTrue(p.snapshot()['condition_met'])
            p.record(required + 1, allowed=False)
            self.assertEqual(p.streak, 0)
            p.record(required + 2, allowed=True)
            p.record(required + 3, error='failure')
            self.assertEqual(p.streak, 0)
            p.set_frequency('low' if frequency != 'low' else 'high')
            self.assertEqual(p.snapshot()['recent'], [])

    def test_invalid_and_unmatched_response_rejected(self):
        validate_response(response(), 'request', frames())
        for key, value in [('schema', True), ('variant', 'v3'), ('request_id', 'old'),
                           ('observed_at', 1010), ('frame_count', True), ('allowed', 1),
                           ('reminder_enabled', True), ('server_s', float('nan')),
                           ('execution_backend', 'guessed'), ('prompt_sha256', 'bad')]:
            data = response()
            data[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_response(data, 'request', frames())


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_v35_validates_actual_prompt_and_rejects_relabelled_score(self):
        prediction = dict(past='holding controller', now='playing game', intent='CONTINUING_ACTIVITY',
                          attention='CASUAL', decision='ASK_PERMISSION', reason='controller in hands', score=.8)
        override = {}
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(body['variant'], 'v3_5')
            self.assertEqual([f['timestamp'] for f in body['frames']], [1001, 1006, 1011])
            result = response(body['request_id'])
            result.update(variant='v3_5', ysi_ref=V35_YSI_REF, prompt_sha256=V35_PROMPT_SHA256,
                          prediction=prediction, raw=json.dumps(prediction), raw_decision=prediction['decision'],
                          now=prediction['now'], score=.8, issues=[])
            result['config'].update(prompt_id=V35_PROMPT_ID, max_new_tokens=160, language='en')
            result.update(override)
            return httpx.Response(200, json=result)
        factory = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw)
        with patch.dict(os.environ):
            os.environ.pop('MINDMATE_PI_SCENE_VARIANT', None)
            client = PiBenchmarkClient(CONFIG, client_factory=factory)
            os.environ['MINDMATE_PI_SCENE_VARIANT'] = 'j'
            self.assertEqual(PiBenchmarkClient(CONFIG).variant, 'j')
        result = await client.infer(frames())
        self.assertEqual(result['prediction'], prediction)
        for key, value in [('variant','v3'), ('score',.99), ('prompt_sha256','b'*64), ('ysi_ref','old')]:
            override = {key:value}
            with self.subTest(key=key), self.assertRaises(ValueError):
                await client.infer(frames())

    async def test_authenticated_public_route_and_fixed_j(self):
        seen = []
        def handler(request):
            seen.append(request)
            body = json.loads(request.content)
            self.assertEqual(body['variant'], 'j')
            self.assertEqual(set(body), {'variant', 'request_id', 'frames'})
            self.assertEqual(request.headers['X-API-Key'], 'fake-test-token')
            self.assertIn('/users/user%2Fname/inference/vlm/v1/benchmark', str(request.url))
            return httpx.Response(200, json=response(body['request_id']))
        factory = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw)
        client = PiBenchmarkClient(CONFIG, variant='j', client_factory=factory)
        self.assertTrue((await client.infer(frames()))['allowed'])
        self.assertEqual(len(seen), 1)

    async def test_redirect_not_followed(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(302, headers={'Location': 'https://elsewhere.invalid'})
        factory = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw)
        with self.assertRaises(httpx.HTTPStatusError):
            await PiBenchmarkClient(CONFIG, client_factory=factory).infer(frames())
        self.assertEqual(len(calls), 1)

    async def test_duplicate_json_and_bad_spacing_rejected(self):
        factory = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b'{"schema":1,"schema":1}')), **kw)
        client = PiBenchmarkClient(CONFIG, client_factory=factory)
        with self.assertRaises(ValueError):
            await client.infer(frames())
        photos = frames()
        photos[1]['timestamp'] += .3
        with self.assertRaises(ValueError):
            await client.infer(photos)


class SceneTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 0
        self.ui, self.camera, self.client = UI(), Camera(), Client()
        self.scene = PiSceneAnalysis(CONFIG, self.ui, clock=lambda: self.now, client=self.client)

    async def asyncTearDown(self):
        self.client.release.set()
        await self.scene.close()

    async def round(self, offset=0):
        self.now = offset
        self.ui.request = True
        await self.scene.tick(self.camera)
        for frame in frames():
            photo = dict(frame, captured_at=frame['captured_at'] + offset,
                         timestamp=frame['timestamp'] + offset)
            self.camera.frames.append(photo)
            self.now = photo['captured_at']
            await self.scene.tick(self.camera)
        await asyncio.sleep(0)
        await self.scene.tick(self.camera)

    async def test_preview_never_calls_and_no_old_photos(self):
        self.camera.frames = [dict(f, captured_at=f['captured_at'] - 30) for f in frames()]
        await self.scene.tick(self.camera)
        self.assertFalse(self.scene.needs_camera)
        self.assertEqual(self.client.calls, [])
        self.ui.request = True
        await self.scene.tick(None)
        self.assertTrue(self.scene.needs_camera)
        await self.scene.tick(self.camera)
        self.assertEqual(self.scene.frames, [])

    async def test_result_expires_after_last_photo_not_response(self):
        await self.round()
        self.assertTrue(self.ui.state['scene_judgement']['action_ready'])
        self.assertFalse(self.ui.state['scene_auto'])
        self.now = 31.01
        await self.scene.tick(self.camera)
        self.assertFalse(self.ui.state['scene_judgement']['action_ready'])
        self.assertEqual(self.ui.state['scene_judgement']['reason'], '최신 관측 필요')

    async def test_three_rounds_not_three_photos(self):
        self.ui.state['proactive_frequency'] = 'low'
        await self.round()
        self.assertEqual(self.ui.state['scene_judgement']['streak'], 1)
        self.assertFalse(self.ui.state['scene_judgement']['action_ready'])
        await self.round(12)
        await self.round(24)
        self.assertEqual(len(self.client.calls), 3)
        self.assertTrue(self.ui.state['scene_judgement']['action_ready'])

    async def test_frequency_change_resets_and_discards_late_response(self):
        self.client.release.clear()
        await self.round()
        self.ui.state['proactive_frequency'] = 'medium'
        await self.scene.tick(self.camera)
        self.assertEqual(self.ui.state['scene_status'], 'draining')
        self.ui.request = True
        await self.scene.tick(self.camera)
        self.assertEqual(len(self.client.calls), 1)
        self.client.release.set()
        await asyncio.sleep(0)
        await self.scene.tick(self.camera)
        self.assertEqual(self.scene.policy.streak, 0)
        self.assertIsNone(self.scene.result)

    async def test_wake_cancel_immediate_and_close_drains(self):
        self.client.release.clear()
        await self.round()
        await self.scene.cancel('conversation_started')
        self.assertTrue(self.scene.busy)
        closing = asyncio.create_task(self.scene.close())
        await asyncio.sleep(0)
        self.assertFalse(closing.done())
        self.client.release.set()
        await closing
        self.assertIsNone(self.scene.result)

    async def test_camera_failure_discards_inflight_result(self):
        self.client.release.clear()
        await self.round()
        self.camera.error = 'disconnected'
        await self.scene.tick(self.camera)
        self.assertEqual(self.ui.state['scene_status'], 'draining')
        self.client.release.set()
        await asyncio.sleep(0)
        await self.scene.tick(self.camera)
        self.assertIsNone(self.scene.result)
        self.assertEqual(self.scene.policy.streak, 0)

    async def test_missed_capture_never_sends_fake_triplet(self):
        self.ui.request = True
        await self.scene.tick(self.camera)
        self.now = 1
        self.camera.frames = [frames()[0]]
        await self.scene.tick(self.camera)
        self.now = 6.4
        self.camera.frames.append(dict(frames()[1], captured_at=6.4))
        await self.scene.tick(self.camera)
        self.assertEqual(self.ui.state['scene_status'], 'error')
        self.assertEqual(self.client.calls, [])

    async def test_503_visible_and_no_auto_retry(self):
        self.client.error = httpx.HTTPStatusError('unavailable',
            request=httpx.Request('POST', 'https://example.invalid'), response=httpx.Response(503))
        await self.round()
        self.assertIn('분석 서버', self.ui.state['scene_notice'])
        for _ in range(5):
            await self.scene.tick(self.camera)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(self.scene.policy.streak, 0)
