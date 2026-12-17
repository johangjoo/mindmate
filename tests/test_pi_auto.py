from pathlib import Path
import asyncio
from datetime import datetime, timedelta, timezone
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from proactive.pi_runtime import PiProactiveRuntime
from proactive.policy import candidate
from proactive.playback import play_reminder


NOW = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
CONFIG = SimpleNamespace(memory_server_url='https://example.invalid', memory_user_id='test',
                         memory_api_key='fake-test-key')


class UI:
    def __init__(self, frequency='high'):
        self.state = dict(mode='idle', pir='motion', proactive_frequency=frequency)
        self.character_id = 'study'
        self.request = False

    def update(self, **values):
        self.state.update(values)

    def take_scene_request(self):
        value, self.request = self.request, False
        return value


class Camera:
    def __init__(self):
        self.frames = []
        self.frame_lock = threading.Lock()
        self.error = None
        self.last_scene_change = 0
        self.controllable = True
        self.hand_enabled = False
        self.people = None
        self.start = Mock()
        self.close = Mock()

    def add(self, at, signature=50):
        self.frames.append(dict(captured_at=at, timestamp=1000+at, jpeg='dGVzdA==', signature=[signature]*64))
        if self.people is not None:
            self.frames[-1]['presence'] = dict(people=self.people, ok=True, at=at)

    def latest_frame(self):
        return dict(self.frames[-1]) if self.frames else None

    def set_hand_enabled(self, enabled):
        self.hand_enabled = enabled


class VLM:
    variant = 'j'

    def __init__(self):
        self.calls = []
        self.allowed = True
        self.error = None
        self.release = asyncio.Event()
        self.release.set()

    async def infer(self, frames):
        self.calls.append([dict(f) for f in frames])
        await self.release.wait()
        if self.error:
            raise self.error
        return dict(valid=True, allowed=self.allowed, now='휴식 중', error=None)


class AutoTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 0
        self.ui, self.camera, self.vlm = UI(), Camera(), VLM()
        self.camera.add(0)
        self.settings = dict(enabled=True, timezone='Asia/Seoul', pause_until=None, settings_version=1,
                             windows=[dict(day=d, start='00:00', end='23:59') for d in range(7)])
        task = dict(task_id=1, title='발표', due_date='2026-12-02', due_time='12:00',
                    scheduled_at='2026-12-02T12:00:00+09:00', timezone='Asia/Seoul', status='pending', revision=0)
        self.tasks = [candidate(task, NOW)]
        self.api = SimpleNamespace(snapshot=AsyncMock(side_effect=self.snapshot), heartbeat=AsyncMock(),
            claim=AsyncMock(return_value={'delivery_id': 'delivery'}), outcome=AsyncMock())
        self.runtime = PiProactiveRuntime(self.api, self.camera, self.ui, CONFIG,
            speak=True, clock=lambda: self.now, scene_client=self.vlm)

    async def snapshot(self):
        return dict(settings=dict(self.settings), candidates=[dict(t) for t in self.tasks],
                    server_time=(NOW+timedelta(seconds=self.now)).isoformat())

    async def asyncTearDown(self):
        self.vlm.release.set()
        await self.runtime.close()

    async def round(self):
        start = max(self.now, self.runtime.next_analysis)
        self.now = start
        self.camera.add(self.now)
        await self.runtime.step()
        for delta in (1, 6, 11):
            self.now = start + delta
            self.camera.add(self.now)
            await self.runtime.step()
        await asyncio.sleep(0)
        await self.runtime.step()

    async def configure_v35(self, frequency, score, attention='CASUAL'):
        await self.runtime.close()
        self.camera.people = 1
        self.vlm.variant = 'v3_5'
        self.vlm.infer = AsyncMock(return_value=dict(
            valid=True, allowed=attention == 'CASUAL', now='watching television', error=None,
            prediction=dict(score=score, attention=attention)))
        self.settings.update(proactive_frequency=frequency)
        self.runtime = PiProactiveRuntime(self.api, self.camera, self.ui, CONFIG,
            speak=True, clock=lambda: self.now, scene_client=self.vlm)

    async def test_v35_requires_one_recent_person_before_automatic_collection(self):
        await self.configure_v35('high', .99)
        self.now = 5
        self.camera.add(self.now)
        for presence in (None, {}, dict(ok=True, people=None, at=5), dict(ok=False, people=1, at=5),
                         dict(ok=1, people=1, at=5), dict(ok=True, people=True, at=5),
                         dict(ok=True, people=0, at=5), dict(ok=True, people=2, at=5),
                         dict(ok=True, people=1, at=2.999), dict(ok=True, people=1, at=5.001),
                         dict(ok=True, people=1, at=float('nan')), dict(ok=True, people=1, at='5')):
            with self.subTest(presence=presence):
                self.camera.frames[-1]['presence'] = presence
                await self.runtime.step()
                self.assertFalse(self.runtime.scene.collecting)
                self.assertIsNone(self.runtime.offer)
        self.vlm.infer.assert_not_awaited()
        self.camera.frames[-1]['presence'] = dict(ok=True, people=1, at=3)
        await self.runtime.step()
        self.assertTrue(self.runtime.scene.collecting)

    async def test_v35_loss_during_collection_drops_photos_no_inference(self):
        await self.configure_v35('high', .99)
        for self.now in (0, 1, 6):
            self.camera.add(self.now)
            await self.runtime.step()
        self.assertEqual(len(self.runtime.scene.frames), 2)
        self.now = 11
        self.camera.people = 0
        self.camera.add(self.now)
        await self.runtime.step()
        await asyncio.sleep(0)
        self.assertEqual(self.runtime.scene.frames, [])
        self.vlm.infer.assert_not_awaited()

    async def test_v35_empty_manual_test_survives_person_change_without_offer(self):
        await self.configure_v35('high', .99)
        self.ui.request = True
        for self.now in (0, 1, 6, 11):
            self.camera.people = 0 if self.now <= 1 else 1
            self.camera.add(self.now)
            await self.runtime.step()
        await asyncio.sleep(0)
        await self.runtime.step()
        self.vlm.infer.assert_awaited_once()
        self.assertEqual(self.ui.state['scene_status'], 'complete')
        self.assertIsNone(self.runtime.take_offer())

    async def test_v35_presence_checked_again_after_handoff_but_not_during_playback(self):
        await self.configure_v35('high', .99)
        await self.round()
        offer = self.runtime.take_offer()
        self.assertIsNotNone(offer)
        self.ui.state['mode'] = 'connecting'
        await self.runtime.step()
        self.assertTrue(self.camera.hand_enabled)
        self.assertTrue(await self.runtime.validate(offer))
        self.camera.people = 2
        self.camera.add(self.now)
        self.assertFalse(await self.runtime.validate(offer))
        self.assertTrue(await self.runtime.validate(offer, playing=True))
        self.camera.people = 1
        self.camera.add(self.now)
        async def pcm(*args, **kwargs):
            self.camera.people = 0
            self.camera.add(self.now)
            yield b'\x01\x00' * 100
        audio = Mock()
        await play_reminder(self.runtime, offer, SimpleNamespace(stream_pcm=pcm), audio,
                            'study', Mock(), AsyncMock())
        self.api.claim.assert_not_awaited()
        audio.queue_output_audio.assert_not_called()

    async def test_v35_queued_offer_cannot_be_taken_after_person_leaves(self):
        await self.configure_v35('high', .99)
        await self.round()
        self.assertIsNotNone(self.runtime.offer)
        self.camera.people = 0
        self.camera.add(self.now)
        self.assertIsNone(self.runtime.take_offer())

    async def test_studio_account_rechecks_task_and_person_after_confirming_scene(self):
        self.ui.studio = True
        await self.configure_v35('high', .99)
        await self.round()
        offer = self.runtime.take_offer()
        self.assertIsNotNone(offer)
        self.runtime.pending = None
        self.ui.state['mode'] = 'connecting'
        self.now = offer.observed + 24
        self.camera.last_scene_change = self.now
        self.camera.add(self.now, signature=160)
        await self.runtime.step()
        self.assertTrue(await self.runtime.validate(offer))
        self.camera.people = 0
        self.camera.add(self.now)
        self.assertFalse(await self.runtime.validate(offer))
        self.assertTrue(await self.runtime.validate(offer, playing=True))
        self.camera.people = 1
        self.camera.add(self.now)
        self.settings['settings_version'] += 1
        self.assertFalse(await self.runtime.validate(offer))
        self.settings['settings_version'] -= 1
        self.tasks.clear()
        self.assertFalse(await self.runtime.validate(offer))
        self.assertFalse(await self.runtime.validate(offer, playing=True))

    async def test_studio_departure_at_final_audio_gate_prevents_playback(self):
        self.ui.studio = True
        await self.configure_v35('high', .99)
        await self.round()
        offer = self.runtime.take_offer()
        async def outcome(delivery, status, *args):
            if status == 'playing':
                self.camera.people = 0
                self.camera.add(self.now, signature=150)
        self.api.outcome.side_effect = outcome
        audio, started, completed = Mock(), Mock(), AsyncMock()
        hold = await play_reminder(self.runtime, offer, None, audio, 'study', started, completed,
                                   make_audio=AsyncMock(return_value=('확인했어?', b'aa')))
        self.assertEqual(hold, '한 명 감지 대기')
        started.assert_not_called()
        audio.queue_output_audio.assert_not_called()
        completed.assert_not_awaited()
        self.assertEqual(self.api.outcome.call_args.args[1], 'interrupted')

    async def test_v35_single_score_mobile_threshold_and_offer_gates(self):
        await self.configure_v35('low', .85)
        await self.round()
        self.assertEqual(self.ui.state['proactive_method'], 'v3_5')
        self.assertEqual(self.ui.state['scene_judgement']['threshold'], .85)
        self.assertIsNotNone(self.runtime.offer)
        self.vlm.infer.assert_awaited_once()
        self.settings.update(proactive_frequency='medium', settings_version=2)
        await self.runtime.refresh()
        self.assertIsNone(self.runtime.take_offer())
        await self.runtime.step()
        self.assertIsNone(self.ui.state['scene_judgement']['score'])
        self.assertEqual(self.ui.state['scene_judgement']['threshold'], .70)
        await self.round()
        self.camera.add(self.now, signature=120)
        self.assertIsNone(self.runtime.take_offer())

    async def test_v35_low_scores_do_not_accumulate_and_focus_blocks_high_score(self):
        await self.configure_v35('medium', .69)
        for _ in range(3):
            await self.round()
            self.assertIsNone(self.runtime.offer)
            self.assertEqual(self.ui.state['scene_judgement']['reason'], '점수 미달')
        self.vlm.infer.return_value.update(allowed=False, prediction=dict(score=.99, attention='FOCUSED'))
        await self.round()
        self.assertIsNone(self.runtime.offer)
        self.assertEqual(self.ui.state['scene_judgement']['reason'], '집중 중')
        self.vlm.infer.return_value.update(allowed=True, prediction=dict(score=.7, attention='CASUAL'))
        await self.round()
        self.assertIsNotNone(self.runtime.take_offer())

    async def test_auto_starts_without_manual_and_counts_rounds_not_frames(self):
        self.ui.state['proactive_frequency'] = 'low'
        await self.round()
        self.assertEqual(len(self.vlm.calls), 1)
        self.assertEqual(self.runtime.scene.policy.streak, 1)
        self.assertIsNone(self.runtime.take_offer())
        self.assertTrue(self.ui.state['scene_auto'])
        await self.round()
        self.assertIsNone(self.runtime.take_offer())
        await self.round()
        self.assertEqual(len(self.vlm.calls), 3)
        self.assertIsNotNone(self.runtime.take_offer())

    async def test_same_result_never_increments_or_offers_twice(self):
        await self.round()
        for _ in range(5):
            await self.runtime.step()
        self.assertEqual(self.runtime.scene.policy.streak, 1)
        self.assertEqual(len(self.vlm.calls), 1)
        self.assertIsNotNone(self.runtime.take_offer())
        self.assertIsNone(self.runtime.take_offer())
        self.assertEqual(self.runtime.cooldown_until, self.now + 300)
        self.ui.state['mode'] = 'listening'
        await self.runtime.step()
        self.ui.state['mode'] = 'idle'
        self.now += 299
        self.camera.add(self.now)
        await self.runtime.step()
        self.assertEqual(len(self.vlm.calls), 1)
        self.assertFalse(self.runtime.scene.collecting)

    async def test_mobile_change_resets_streak_and_pi_updates_same_server_version(self):
        self.settings['proactive_frequency'] = 'medium'
        await self.round()
        self.assertEqual(self.runtime.scene.policy.frequency, 'medium')
        self.assertIsNone(self.runtime.take_offer())
        self.assertEqual(self.ui.state['frequency_settings_version'], 1)
        self.settings.update(proactive_frequency='low', settings_version=2)
        await self.runtime.refresh()
        await self.runtime.step()
        self.assertEqual(self.runtime.scene.policy.frequency, 'low')
        self.assertEqual(self.runtime.scene.policy.streak, 0)
        with self.assertRaises(ValueError):
            await self.ui.save_server_frequency('high', 1)
        self.api.call = AsyncMock(return_value=dict(self.settings, proactive_frequency='high', settings_version=3))
        await self.ui.save_server_frequency('high', 2)
        self.api.call.assert_awaited_once_with('/proactive-settings/frequency', 'PATCH', {
            'proactive_frequency': 'high', 'settings_version': 2,
        })
        self.assertEqual(self.ui.state['proactive_frequency'], 'high')
        self.assertEqual(self.ui.state['frequency_settings_version'], 3)

    async def test_failed_pi_save_requires_fresh_snapshot_and_keeps_previous_value(self):
        self.settings['proactive_frequency'] = 'medium'
        await self.runtime.refresh()
        self.api.call = AsyncMock(side_effect=OSError('offline'))
        with self.assertRaises(ValueError):
            await self.ui.save_server_frequency('low', 1)
        self.assertEqual(self.ui.state['proactive_frequency'], 'medium')
        self.assertIsNone(self.ui.state['frequency_settings_version'])
        self.assertIsNone(self.runtime.snapshot)
        await self.runtime.step()
        self.assertEqual(self.ui.state['frequency_settings_version'], 1)

    async def test_server_allowed_time_presence_tasks_and_attempts_are_required(self):
        for change in ('disabled', 'window', 'pir', 'tasks', 'attempted', 'camera'):
            with self.subTest(change=change):
                self.settings['enabled'] = change != 'disabled'
                self.settings['windows'] = [] if change == 'window' else [dict(day=d,start='00:00',end='23:59') for d in range(7)]
                self.ui.state['pir'] = 'error' if change == 'pir' else 'motion'
                self.camera.error = 'missing' if change == 'camera' else None
                original = self.tasks
                if change == 'tasks':
                    self.tasks = []
                elif change == 'attempted':
                    self.tasks = [dict(self.tasks[0], attempted=True)]
                self.runtime.snapshot = None
                await self.runtime.step()
                self.assertFalse(self.runtime.scene.collecting)
                self.assertIsNone(self.runtime.offer)
                self.assertEqual(self.ui.state['scene_auto'], change != 'disabled')
                self.tasks = original
        self.assertEqual(self.vlm.calls, [])

    async def test_unavailable_analysis_fail_closed_and_interval_is_bounded(self):
        self.vlm.error = OSError('mock offline')
        await self.round()
        self.assertIsNone(self.runtime.take_offer())
        self.assertEqual(self.runtime.scene.policy.streak, 0)
        for _ in range(10):
            await self.runtime.step()
        self.assertEqual(len(self.vlm.calls), 1)
        self.assertEqual(self.runtime.next_analysis, self.now+5)
        self.vlm.error = None
        await self.round()
        self.assertEqual(len(self.vlm.calls), 2)
        self.assertIsNotNone(self.runtime.take_offer())

    async def test_pir_clear_between_motion_pulses_does_not_reset_capture(self):
        await self.runtime.step()
        self.now = 1
        self.camera.add(self.now)
        await self.runtime.step()
        self.ui.state['pir'] = 'clear'
        for at in (6, 11):
            self.now = at
            self.camera.add(at)
            await self.runtime.step()
        await asyncio.sleep(0)
        await self.runtime.step()
        self.assertEqual(len(self.vlm.calls), 1)
        self.assertIsNotNone(self.runtime.take_offer())

    async def test_failed_heartbeat_invalidates_fresh_snapshot_and_offer(self):
        await self.round()
        self.assertIsNotNone(self.runtime.offer)
        self.runtime.fetched = -100
        self.api.heartbeat.side_effect = OSError('mock failure')
        with self.assertRaises(OSError):
            await self.runtime.step()
        self.assertIsNone(self.runtime.snapshot)
        self.assertIsNone(self.runtime.offer)
        self.assertEqual(self.runtime.scene.policy.streak, 0)
        self.api.heartbeat.side_effect = None
        self.now += 5
        self.camera.add(self.now)
        await self.runtime.step()
        self.assertIsNotNone(self.runtime.snapshot)
        self.assertTrue(self.runtime.scene.collecting)

    async def test_wake_during_network_wait_rechecks_mode_and_stop(self):
        for pending_call in ('snapshot', 'heartbeat'):
            with self.subTest(pending_call=pending_call):
                entered, release = asyncio.Event(), asyncio.Event()
                self.runtime.snapshot = None
                self.ui.state['mode'] = 'idle'
                self.camera.set_hand_enabled(False)

                async def paused_snapshot():
                    entered.set()
                    await release.wait()
                    return await self.snapshot()

                async def paused_heartbeat(version):
                    entered.set()
                    await release.wait()

                self.api.snapshot.side_effect = paused_snapshot if pending_call == 'snapshot' else self.snapshot
                self.api.heartbeat.side_effect = paused_heartbeat if pending_call == 'heartbeat' else None
                step = asyncio.create_task(self.runtime.step())
                await asyncio.wait_for(entered.wait(), 1)
                self.ui.state['mode'] = 'connecting'
                release.set()
                await step
                self.assertTrue(self.camera.hand_enabled)
                self.assertFalse(self.runtime.scene.collecting)
                self.assertEqual(self.vlm.calls, [])
                self.assertEqual(self.ui.state['proactive'], '대화 중')

    async def test_frequency_and_scene_changes_reset_consecutive_history(self):
        self.ui.state['proactive_frequency'] = 'low'
        await self.round()
        self.assertEqual(self.runtime.scene.policy.streak, 1)
        self.ui.state['proactive_frequency'] = 'medium'
        await self.runtime.step()
        self.assertEqual(self.runtime.scene.policy.streak, 0)
        await self.round()
        self.assertEqual(self.runtime.scene.policy.streak, 1)
        self.camera.add(self.now, signature=100)
        await self.runtime.step()
        self.assertEqual(self.runtime.scene.policy.streak, 0)
        self.assertIsNone(self.runtime.take_offer())

    async def test_minor_scene_changes_do_not_reset(self):
        self.ui.state['proactive_frequency'] = 'medium'
        await self.round()
        self.camera.add(self.now, signature=51)
        await self.runtime.step()
        self.assertEqual(self.runtime.scene.policy.streak, 1)

    async def test_wake_while_inflight_discards_late_result(self):
        self.vlm.release.clear()
        await self.round()
        self.ui.state['mode'] = 'connecting'
        await self.runtime.step()
        self.assertTrue(self.camera.hand_enabled)
        self.vlm.release.set()
        await asyncio.sleep(0)
        self.ui.state['mode'] = 'idle'
        await self.runtime.step()
        self.assertIsNone(self.runtime.offer)
        self.assertEqual(self.runtime.scene.policy.streak, 0)

    async def test_consumed_offer_survives_live_history_reset_but_not_expiry(self):
        await self.round()
        offer = self.runtime.take_offer()
        self.assertIsNotNone(offer)
        self.ui.state['mode'] = 'connecting'
        await self.runtime.step()
        self.assertEqual(self.runtime.scene.policy.streak, 0)
        self.assertTrue(await self.runtime.validate(offer))
        self.now = offer.observed + 20.01
        self.camera.add(self.now)
        self.assertFalse(await self.runtime.validate(offer))
        self.assertTrue(await self.runtime.validate(offer, playing=True))

    async def test_existing_claim_and_playback_pipeline_is_used(self):
        await self.round()
        offer = self.runtime.take_offer()
        self.ui.state['mode'] = 'connecting'
        await self.runtime.step()
        async def pcm(*args, **kwargs):
            yield b'\x01\x00' * 100
        audio = Mock()
        audio.queue_output_audio.return_value = 100 / 24000
        audio.get_played_output_duration_ms.return_value = 4
        audio.get_buffered_output_duration.return_value = 0
        started, completed = Mock(), AsyncMock()
        await play_reminder(self.runtime, offer, SimpleNamespace(stream_pcm=pcm), audio,
                            'study', started, completed)
        self.api.claim.assert_awaited_once_with(offer.task, offer.settings_version)
        audio.queue_output_audio.assert_called_once()
        started.assert_called_once()
        completed.assert_awaited_once()
        self.assertEqual(self.api.outcome.call_args.args[1], 'completed')

    async def test_speak_off_no_automatic_request_manual_still_works(self):
        self.runtime.speak = False
        await self.runtime.step()
        self.assertFalse(self.runtime.scene.collecting)
        self.ui.request = True
        await self.round()
        self.assertEqual(len(self.vlm.calls), 1)
        self.assertIsNone(self.runtime.take_offer())

    async def test_server_settings_change_after_offer_prevents_claim(self):
        await self.round()
        offer = self.runtime.take_offer()
        self.settings['settings_version'] += 1
        async def pcm(*args, **kwargs):
            yield b'\x01\x00'
        audio = Mock()
        await play_reminder(self.runtime, offer, SimpleNamespace(stream_pcm=pcm), audio,
                            'study', Mock(), AsyncMock())
        self.api.claim.assert_not_awaited()
        audio.queue_output_audio.assert_not_called()
