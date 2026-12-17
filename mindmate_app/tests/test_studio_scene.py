"""Offline filming telemetry. No camera, credentials or model needed."""
import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import mindmate_app  # Load the same sibling imports as the Windows app.
from pi_scene import PiSceneAnalysis
from proactive.pi_runtime import PiProactiveRuntime


class StudioSceneTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0
        self.state = dict(mode='idle', pir='motion', proactive_frequency='medium')
        self.ui = SimpleNamespace(state=self.state, update=self.state.update, studio=True,
                                  character_id='study', take_scene_request=lambda: False)
        self.camera = SimpleNamespace(frames=[], frame_lock=threading.Lock(), close=Mock())
        self.camera.latest_frame = lambda: self.camera.frames[-1]
        self.result = dict(valid=True, allowed=True, error=None, now='checking phone',
                           prediction=dict(attention='CASUAL', score=.76, intent='TAKING_BREAK',
                                           reason='phone held in hand'))
        self.client = SimpleNamespace(variant='v3_5', infer=AsyncMock(return_value=self.result))
        task = dict(task_id=1, title='보고서 제출', due_date='2026-12-15', due_time='13:00:00',
                    expires_at='2026-12-15T13:00:00+09:00', version='v1')
        self.snapshot = dict(server_time='2026-12-15T12:00:00+09:00',
            settings=dict(enabled=True, timezone='Asia/Seoul', settings_version=2,
                          windows=[dict(day=2, start='09:00', end='15:00')]),
            candidates=[dict(task, task_id=2, title='다른 일정'), task])
        self.api = SimpleNamespace(snapshot=AsyncMock(return_value=self.snapshot), heartbeat=AsyncMock())

    async def run_round(self):
        runtime = PiProactiveRuntime(self.api, self.camera, self.ui, None,
                                     clock=lambda: self.now, scene_client=self.client)
        self.addAsyncCleanup(runtime.close)
        for self.now in (0, 1, 6, 11):
            self.camera.frames.append(dict(captured_at=self.now, signature=[0] * 64,
                                           presence=dict(at=self.now, people=1, ok=True)))
            await runtime.step()
        await asyncio.sleep(0)
        await runtime.step()
        self.client.infer.assert_awaited_once()
        return runtime

    async def test_chosen_task_and_scene_mirror_the_actual_offer(self):
        runtime = await self.run_round()
        self.assertEqual(self.state['studio_task'], runtime.offer.task['title'])
        self.assertEqual(self.state['studio_task'], '보고서 제출')
        self.assertEqual(self.state['studio_due_date'], '2026-12-15')
        self.assertEqual(self.state['studio_due_time'], '13:00:00')
        self.assertNotIn('다른 일정', str(self.state))
        self.assertEqual(self.state['studio_evidence'], 'phone held in hand')
        self.assertEqual(self.state['studio_intent'], 'TAKING_BREAK')
        self.assertEqual(self.state['scene_judgement']['threshold'], .70)
        self.assertEqual(self.state['proactive'], '알림 준비')
        self.snapshot['candidates'].clear()
        await runtime.step()
        for key in ('studio_task', 'studio_due_date', 'studio_due_time', 'studio_evidence', 'studio_intent'):
            self.assertEqual(self.state[key], '')

    async def test_observation_is_not_permission_and_server_failure_clears_title(self):
        self.result['prediction'].update(score=.99, attention='FOCUSED')
        self.result['allowed'] = False
        runtime = await self.run_round()
        self.assertIsNone(runtime.offer)
        self.assertEqual(self.state['studio_evidence'], 'phone held in hand')
        self.assertEqual(self.state['proactive'], '집중 중')
        self.now = 35
        self.api.snapshot.side_effect = OSError()
        with self.assertRaises(OSError):
            await runtime.step()
        self.assertEqual(self.state['studio_task'], '')
        self.assertEqual(self.state['studio_evidence'], '')

    async def test_manual_analysis_only_reports_valid_evidence(self):
        scene = PiSceneAnalysis(None, self.ui, clock=lambda: self.now, client=self.client)
        self.addAsyncCleanup(scene.close)
        scene.result, scene.result_at = self.result, self.now
        scene._publish()
        self.assertEqual(self.state['studio_evidence'], 'phone held in hand')
        self.assertNotIn('studio_task', self.state)
        self.result.update(valid=False, allowed=None)
        scene._publish()
        self.assertEqual(self.state['studio_evidence'], '')
        self.assertEqual(self.state['studio_intent'], '')

    async def test_standard_app_has_no_additional_fields(self):
        del self.ui.studio
        runtime = await self.run_round()
        self.assertIsNotNone(runtime.offer)
        self.assertFalse(any(key.startswith('studio_') for key in self.state))
