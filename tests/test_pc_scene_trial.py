"""PC trial through the real HTTPS adapter with a synthetic camera and HTTP transport."""
import asyncio
import json
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

import httpx
from pc_test_app.backend import Desk, SimulatedGesture
from pc_test_app.scene_trial import _client
from proactive.vlm_benchmark import CONFIG
from proactive.ysi_score import V35_PROMPT_SHA256, V35_YSI_REF


class Camera(SimulatedGesture):
    def __init__(self):
        super().__init__()
        self.frames = []
        self.hands = False

    def latest_frame(self):
        return dict(captured_at=time.monotonic(), jpeg='preview-only')

    def frames_after(self, since):
        return [f for f in self.frames if f['captured_at'] > since]

    def add(self, offset):
        at = 100.1 + offset
        self.frames.append(dict(captured_at=at, timestamp=100000 + offset, jpeg=f'image-{offset}',
                                signature='must stay local'))
        self.now = at

    def set_hand_enabled(self, enabled):
        self.hands = enabled


class TrialTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        desk = self.desk = Desk(session_runner=lambda d: d.control.get())
        self.addAsyncCleanup(desk.close)
        self.camera = desk.gesture = Camera()
        desk.camera_source = 'real'
        desk.config_ready = True
        desk.scene = 'study'
        desk.viewers = 1
        desk._config = SimpleNamespace(memory_user_id='test account', memory_server_url='https://example.invalid',
                                       memory_api_key='dummy')
        self.requests = []
        self.camera.now = 100
        self.camera.add(-1)
        self.camera.now = 100
        desk.scene_trial.clock = lambda: self.camera.now
        self.attention = 'CASUAL'
        self.release, self.started = asyncio.Event(), asyncio.Event()
        self.release.set()
        self.stale = False

        def fixture(config):
            client = _client(config)
            client.client_factory = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(self.reply), **kw)
            return client
        desk.scene_trial.client_factory = fixture

    async def reply(self, request):
        body = json.loads(request.content)
        self.requests.append((request,body))
        self.started.set()
        await self.release.wait()
        self.camera.now += 1.2
        pred = dict(past='holding controller', now='playing video game', intent='CONTINUING_ACTIVITY',
                    attention=self.attention, score=.8, decision='WAIT', reason='controller in both hands')
        return httpx.Response(200,json=dict(schema=1,request_id=body['request_id'], variant='v3_5',
            observed_at=body['frames'][-1]['timestamp'], frame_count=3, valid=True, allowed=self.attention=='CASUAL',
            now=pred['now'], prediction=pred, error=None, input_tokens=123, output_tokens=45, run_index=1,
            server_instance='fixture', model_loaded_for_request=False, config=CONFIG['v3_5'], ysi_ref=V35_YSI_REF,
            reminder_enabled=False, prompt_sha256='a'*64 if self.stale else V35_PROMPT_SHA256,
            request_prompt_sha256='b'*64, generation_s=1.1, preprocess_s=.02, postprocess_s=.02, setup_s=.01,
            decode_s=.01, server_s=1.15, raw=json.dumps(pred), score=.8, raw_decision='WAIT', issues=[]))

    async def run_round(self, *, middle=5, wait=True):
        await self.desk.command(dict(type='scene_trial'))
        self.camera.add(0)
        await asyncio.sleep(0)
        self.camera.add(middle)
        self.camera.add(10)
        if wait:
            await asyncio.wait_for(self.desk.scene_trial.task, timeout=2)
        else:
            await asyncio.wait_for(self.started.wait(), timeout=2)

    async def test_real_adapter_exact_triplet_one_upload_no_intervention(self):
        await self.run_round()
        [(request, body)] = self.requests
        self.assertEqual(str(request.url),'https://example.invalid/users/test%20account/inference/vlm/v1/benchmark')
        self.assertEqual(request.headers['X-API-Key'], 'dummy')
        self.assertEqual(body['variant'],'v3_5')
        self.assertEqual(body['frames'], [dict(timestamp=100000+i, jpeg=f'image-{i}') for i in (0,5,10)])
        data = self.desk.snapshot()
        self.assertNotIn('image-',json.dumps(data))
        self.assertNotIn('dummy',json.dumps(data))
        self.assertFalse(data['active'])
        self.assertEqual(data['scene'],'study')
        trial = data['scene_trial']
        self.assertEqual(trial['phase'],'done')
        self.assertAlmostEqual(trial['roundtrip_s'],1.2)
        self.assertEqual([x['allowed'] for x in trial['result']['levels'].values()],[True,True,False])

    async def test_focused_despite_high_score(self):
        self.attention='FOCUSED'
        await self.run_round()
        self.assertFalse(any(x['allowed'] for x in self.desk.scene_trial.snapshot()['result']['levels'].values()))

    async def test_missing_slot_does_not_submit(self):
        await self.run_round(middle=5.4)
        self.assertEqual(self.requests,[])
        self.assertEqual(self.desk.scene_trial.snapshot()['phase'],'error')

    async def test_wrong_prompt_does_not_publish_result(self):
        self.stale = True
        await self.run_round()
        self.assertEqual(self.desk.scene_trial.snapshot()['phase'],'error')
        self.assertNotIn('result',self.desk.scene_trial.snapshot())

    async def test_loss_of_last_viewer_prevents_capture(self):
        await self.desk.command(dict(type='scene_trial'))
        self.desk.viewers=0
        await self.desk.scene_trial.task
        self.assertEqual(self.requests,[])
        self.assertEqual(self.desk.scene_trial.snapshot()['phase'],'idle')

    async def test_voice_cancels_pending_trial_and_blocks_late_success(self):
        self.release.clear()
        try:
            await self.run_round(wait=False)
            self.desk.start_session()
            self.assertTrue(self.camera.hands)
            self.assertEqual(self.desk.scene_trial.snapshot()['phase'],'draining')
            with self.assertRaises(ValueError):
                await self.desk.command(dict(type='scene_trial'))
        finally:
            self.release.set()
        await self.desk.scene_trial.task
        self.assertEqual(self.desk.scene_trial.snapshot(),dict(phase='idle'))
        self.assertEqual(len(self.requests),1)
