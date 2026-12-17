"""Full camera-gate and playback checks using mock in-memory observations."""
import asyncio
import threading
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

from mindmate_app.rehearsal_schedule import RehearsalRuntime, RehearsalSchedule
from proactive.playback import play_reminder


class RehearsalScheduleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.seconds = 0
        # Tuesday 23:59:55 real, Tuesday 12:40 in the scene.
        self.real = datetime.fromisoformat('2026-12-15T23:59:55+09:00')
        self.simulated = self.real.replace(hour=12, minute=40, second=0)
        self.settings = dict(enabled=True, timezone='Asia/Seoul', settings_version=8,
                             proactive_frequency='medium',
                             windows=[dict(day=2, start='23:00', end='01:00')])
        self.api = SimpleNamespace(call=AsyncMock(return_value=self.settings))
        self.schedule = self.new_schedule()
        self.client = self.schedule.client(self.api)

    def new_schedule(self, **kwargs):
        return RehearsalSchedule(
            lambda: self.simulated + timedelta(seconds=self.seconds),
            wall_clock=lambda: self.real + timedelta(seconds=self.seconds), **kwargs)

    def tearDown(self):
        self.assertTrue(self.api.call.await_count)
        self.assertEqual(self.api.call.await_args_list,
                         [call('/proactive-settings')] * self.api.call.await_count)

    async def test_claim_survives_new_client_and_reset_invalidates_old_offer(self):
        task = (await self.client.snapshot())['candidates'][0]
        self.assertEqual(task['due_time'], '13:00')
        self.assertFalse(task['attempted'])
        with self.assertRaises(ValueError):
            await self.client.claim(task, 7)
        claim = await self.client.claim(task, 8)
        self.assertTrue(self.schedule.attempted)
        self.assertFalse(self.schedule.completed)
        other = self.schedule.client(self.api)
        self.assertTrue((await other.snapshot())['candidates'][0]['attempted'])
        with self.assertRaises(ValueError):
            await other.claim(task, 8)
        await self.client.outcome(claim['delivery_id'], 'deferred')
        self.assertEqual(self.schedule.row['status'], 'pending')
        self.assertFalse(self.schedule.completed)
        new = self.new_schedule().client(self.api)
        entry = (await new.snapshot())['candidates'][0]
        self.assertFalse(entry['attempted'])
        with self.assertRaises(ValueError):
            await new.claim(task, 8)
        with self.assertRaises(ValueError):
            await new.outcome(claim['delivery_id'], 'completed')
        await new.claim(entry, 8)

    async def test_expiry_uses_simulation_time(self):
        task = (await self.client.snapshot())['candidates'][0]
        self.assertEqual(datetime.fromisoformat(task['expires_at']), self.real+timedelta(minutes=20))
        self.seconds = 1200
        self.assertEqual((await self.client.snapshot())['candidates'], [])
        with self.assertRaises(ValueError):
            await self.client.claim(task, 8)

    async def test_custom_deadline_can_cross_midnight(self):
        self.simulated = self.simulated.replace(hour=23, minute=50)
        self.schedule = self.new_schedule(title='  생신 케이크 수령  ', due='00:10')
        self.client = self.schedule.client(self.api)
        runtime = self.runtime()
        await self.step(runtime)
        offer = runtime.take_offer()
        self.assertIsNotNone(offer)
        self.assertEqual(offer.task['title'], '생신 케이크 수령')
        self.assertEqual(offer.task['due_date'], '2026-12-16')
        self.assertEqual(offer.task['due_time'], '00:10')
        self.assertIn('내일 0시 10분', runtime.text(offer))
        self.assertEqual(datetime.fromisoformat(offer.task['expires_at']), self.real+timedelta(minutes=20))
        self.seconds = 1200
        self.assertFalse(await runtime.validate(offer))

    async def test_boundaries_and_invalid_settings(self):
        with self.subTest(same_time=True):
            item = self.new_schedule(due='12:40').row
            self.assertEqual(item['scheduled_at'], '2026-12-16T12:40:00+09:00')
        for due in ('24:00','23:60','9:05','13:00:00','13:00\n',None):
            with self.subTest(due=due), self.assertRaises(ValueError):
                self.new_schedule(due=due)
        for title in (' ', None, 'a'*151, 'x\x00y'):
            with self.subTest(title=title), self.assertRaises(ValueError):
                self.new_schedule(title=title)
        entry = await self.new_schedule(due='00:00').client(self.api).snapshot()
        self.assertEqual(entry['candidates'][0]['due_date'], '2026-12-16')

    async def test_pause_uses_real_time_and_changes_fail_closed(self):
        self.settings['pause_until'] = (self.real+timedelta(seconds=2)).isoformat()
        task = (await self.client.snapshot())['candidates'][0]
        with self.assertRaises(ValueError):
            await self.client.claim(task, 8)
        self.seconds = 3
        receipt = await self.client.claim(task, 8)
        self.settings.update(enabled=False, settings_version=9)
        await self.client.snapshot()
        with self.assertRaises(ValueError):
            await self.client.outcome(receipt['delivery_id'], 'playing')
        await self.client.outcome(receipt['delivery_id'], 'deferred')

    def runtime(self):
        state = dict(mode='idle', pir='motion', proactive_frequency='high', memory_enabled=True)
        ui = SimpleNamespace(state=state, update=state.update, studio=True,
                             character_id='study', take_scene_request=lambda:False)
        camera = SimpleNamespace(frames=[], frame_lock=threading.Lock(), close=Mock())
        camera.latest_frame = lambda: camera.frames[-1]
        prediction = dict(attention='CASUAL', score=.76, intent='TAKING_BREAK', reason='phone in hand')
        scene = SimpleNamespace(variant='v3_5', infer=AsyncMock(return_value=dict(
            valid=True, allowed=True, error=None, now='checking phone', prediction=prediction)))
        runtime = RehearsalRuntime(self.client, camera, ui, None, clock=lambda:self.seconds,
                                   scene_client=scene)
        self.addAsyncCleanup(runtime.close)
        return runtime

    async def step(self, runtime):
        for self.seconds in (0, 1, 6, 11):
            runtime.camera.frames.append(dict(captured_at=self.seconds, signature=[0]*64,
                                              presence=dict(at=self.seconds, people=1, ok=True)))
            await runtime.step()
        await asyncio.sleep(0)
        await runtime.step()

    async def test_real_hours_override_scene_even_if_1240_is_allowed(self):
        self.settings['windows'] = [dict(day=2, start='10:00', end='14:00')]
        runtime = self.runtime()
        await self.step(runtime)
        self.assertIn('허용시간 밖', runtime.ui.state['proactive'])
        runtime.scene.client.infer.assert_not_awaited()
        self.assertIsNone(runtime.take_offer())

    async def test_motion_or_departure_invalidates_inflight_analysis(self):
        for level, people in ((21, 1), (0, 0)):
            with self.subTest(level=level, people=people):
                self.seconds = 0
                runtime = self.runtime()
                release = asyncio.Event()
                infer = runtime.scene.client.infer
                result = infer.return_value

                async def delayed(*args, **kwargs):
                    await release.wait()
                    return result

                infer.side_effect = delayed
                try:
                    await self.step(runtime)
                    self.assertTrue(runtime.scene.busy)
                    generation = runtime.scene.generation
                    self.seconds += 1
                    runtime.camera.frames.append(dict(captured_at=self.seconds, signature=[level]*64,
                                                      presence=dict(at=self.seconds, people=people, ok=True)))
                    await runtime.step()
                    self.assertGreater(runtime.scene.generation, generation)
                finally:
                    release.set()
                await asyncio.sleep(0)
                await runtime.step()
                self.assertIsNone(runtime.take_offer())
                self.assertFalse(self.schedule.attempted)

    async def test_unconfirmed_scene_must_still_be_current_at_handoff(self):
        for elapsed, level, changed, people, reason in (
            (1, 21, False, 1, '장면 변경'), (1, 0, True, 1, '장면 변경'),
            (21, 0, False, 1, '영상 판단 만료'), (1, 0, False, 0, '한 명 감지 대기')
        ):
            with self.subTest(reason=reason, level=level):
                self.seconds = 0
                runtime = self.runtime()
                await self.step(runtime)
                self.assertIsNotNone(runtime.offer)
                self.seconds += elapsed
                runtime.camera.frames.append(dict(captured_at=self.seconds, signature=[level]*64,
                                                  presence=dict(at=self.seconds, people=people, ok=True)))
                if changed:
                    runtime.camera.last_scene_change = self.seconds
                self.assertEqual(runtime.gate(runtime.offer), reason)
                self.assertIsNone(runtime.take_offer())
                self.assertFalse(self.schedule.attempted)

    async def test_confirmed_scene_allows_motion_but_checks_people_until_playback(self):
        runtime = self.runtime()
        await self.step(runtime)
        candidate = runtime.offer
        offer = runtime.take_offer()
        self.assertIsNotNone(offer)
        runtime.pending = None  # Studio transfers it to the conversation engine.
        runtime.ui.state['mode'] = 'connecting'
        await runtime.step()
        for elapsed, level, people, reason in (
            (2, 21, 1, None), (4, 0, 0, '한 명 감지 대기'),
            (5, 0, 2, '한 명 감지 대기'), (6, 0, 1, None), (21, 0, 1, None)
        ):
            self.seconds = offer.observed + elapsed
            runtime.camera.last_scene_change = self.seconds
            runtime.camera.frames.append(dict(captured_at=self.seconds, signature=[level]*64,
                                              presence=dict(at=self.seconds, people=people, ok=True)))
            self.assertEqual(await runtime.validate(offer), reason is None)
            self.assertEqual(runtime.validation_reason, reason)
            self.assertTrue(await runtime.validate(offer, playing=True))
        self.assertEqual(runtime.gate(candidate), '영상 판단 만료')
        runtime.camera.frames[-1]['presence']['at'] -= 3
        self.assertEqual(runtime.gate(offer), '최신 인원 확인 대기')
        self.seconds += 3
        self.assertEqual(runtime.gate(offer), '카메라 확인 필요')
        self.api.call.side_effect = TimeoutError('private')
        self.assertFalse(await runtime.validate(offer))
        self.assertEqual(runtime.validation_reason, '서버 확인 필요')
        self.assertFalse(self.schedule.attempted)
        self.assertTrue(runtime.cooling_down(offer.task))

    async def test_motion_during_synthesis_and_departure_during_playback_do_not_cut_speech(self):
        runtime = self.runtime()
        await self.step(runtime)
        offer = runtime.take_offer()
        runtime.pending = None
        runtime.ui.state['mode'] = 'thinking'
        async def pcm(*args, **kwargs):
            self.seconds = offer.observed + 23
            runtime.camera.last_scene_change = self.seconds
            runtime.camera.frames.append(dict(captured_at=self.seconds, signature=[200]*64,
                                              presence=dict(at=self.seconds, people=1, ok=True)))
            await runtime.step()
            yield b'aa'

        def queue(data):
            runtime.camera.frames[-1]['presence']['people'] = 0
            runtime.camera.frames[-1]['signature'] = [100]*64
            return .05

        audio = SimpleNamespace(reset_output_tracking=Mock(), queue_output_audio=Mock(side_effect=queue),
                                clear_output_audio=Mock(), get_buffered_output_duration=Mock(side_effect=[.05, 0]),
                                get_played_output_duration_ms=Mock(return_value=50))
        done = AsyncMock()
        await play_reminder(runtime, offer, SimpleNamespace(stream_pcm=pcm), audio, 'study', Mock(), done)
        audio.queue_output_audio.assert_called_once_with(b'aa')
        audio.clear_output_audio.assert_not_called()
        done.assert_awaited_once()
        self.assertTrue(self.schedule.completed)

    async def test_runtime_revalidates_offer_across_real_midnight_and_plays_once(self):
        original = dict(self.schedule.row)
        runtime = self.runtime()
        await self.step(runtime)
        runtime.scene.client.infer.assert_awaited_once()
        self.assertEqual(runtime.ui.state['proactive_frequency'], 'medium')
        offer = runtime.take_offer()
        self.assertIsNotNone(offer)
        self.assertIn('오늘 13시', runtime.text(offer))
        self.assertEqual(offer.task['title'], '보고서 제출')
        audio = SimpleNamespace(reset_output_tracking=Mock(), queue_output_audio=Mock(return_value=.05),
                                get_buffered_output_duration=Mock(return_value=0),
                                get_played_output_duration_ms=Mock(return_value=50))
        done = AsyncMock()
        started = Mock()
        await play_reminder(runtime, offer, None, audio, 'study', started, done,
                            make_audio=AsyncMock(return_value=('제출했어?', b'xx')))
        started.assert_called_once()
        done.assert_awaited_once_with('제출했어?')
        self.assertTrue(self.schedule.completed)
        self.assertEqual(self.schedule.row, original)
        await runtime.refresh()
        self.assertFalse(runtime.snapshot['candidates'])
        self.assertFalse(await runtime.validate(offer))
        self.assertFalse((await self.schedule.client(self.api).snapshot())['candidates'])
