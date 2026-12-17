"""Robot automatic openings with synthetic camera, API, audio and Realtime events."""
import asyncio
from datetime import timedelta
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from console_session import run_console_session
from proactive.pi_runtime import PiProactiveRuntime
from proactive.policy import candidate
from ui_bridge import KioskBridge
from test_gesture_session import FakeClient, until
from test_pi_auto import Camera, CONFIG, NOW
from test_reminder_opener import OpenerAudio


class TraceUI(KioskBridge):
    def __init__(self):
        # Use the protocol flag without opening a local Pi settings file.
        super().__init__()
        self.pi_mode = True
        self.trace = []
        self.update(mode='idle', pir='motion', proactive_frequency='medium', pi_mode=True)

    def update(self, **changes):
        super().update(**changes)
        state = self.state.get('intervention_state')
        if state is not None and (not self.trace or state != self.trace[-1]):
            self.trace.append(state)


class RobotInterventionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 0.0
        self.ui, self.camera = TraceUI(), Camera()
        self.camera.people = 1
        self.camera.add(self.now)
        self.settings = dict(enabled=True, timezone='Asia/Seoul', pause_until=None,
            settings_version=1, proactive_frequency='medium',
            windows=[dict(day=d, start='00:00', end='23:59') for d in range(7)])
        task = dict(task_id=1, title='모의 일정', due_date='2026-12-02', due_time='12:00',
            scheduled_at='2026-12-02T12:00:00+09:00', timezone='Asia/Seoul',
            status='pending', revision=0)
        self.tasks = [candidate(task, NOW)]
        self.api = SimpleNamespace(snapshot=AsyncMock(side_effect=self.snapshot),
            heartbeat=AsyncMock(), claim=AsyncMock(return_value={'delivery_id': 'mock-delivery'}),
            outcome=AsyncMock())
        self.release_vlm = asyncio.Event()
        self.release_tts = asyncio.Event()
        self.release_tts.set()
        self.score = .99
        self.vlm = SimpleNamespace(variant='v3_5', infer=AsyncMock(side_effect=self.infer))
        self.runtime = self.make_runtime(robot=True)
        self.client, self.audio, self.controls = FakeClient(), OpenerAudio(), asyncio.Queue()
        self.session = None
        self.tts_calls = 0
        self.pcm = b'\x01\x00' * 2400
        self.poll = patch('console_session.poll_console_command', return_value=None)
        self.poll.start()

    def make_runtime(self, **kwargs):
        return PiProactiveRuntime(self.api, self.camera, self.ui, CONFIG, speak=True,
            clock=lambda: self.now, scene_client=self.vlm, **kwargs)

    async def asyncTearDown(self):
        if self.session is not None:
            self.session.cancel()
            await asyncio.gather(self.session, return_exceptions=True)
        self.release_vlm.set()
        self.release_tts.set()
        await self.runtime.close()
        self.poll.stop()

    async def snapshot(self):
        return dict(settings=dict(self.settings), candidates=[dict(t) for t in self.tasks],
            server_time=(NOW + timedelta(seconds=self.now)).isoformat())

    async def infer(self, frames):
        self.assertEqual(len(frames), 3)
        await self.release_vlm.wait()
        return dict(valid=True, allowed=True, now='synthetic rest', error=None,
            prediction=dict(score=self.score, attention='CASUAL'))

    async def offer(self, *, accept=True):
        for self.now in (0, 1, 6, 11):
            self.camera.add(self.now)
            await self.runtime.step()
        await until(lambda: self.vlm.infer.await_count == 1)
        self.assertEqual(self.ui.state['intervention_state'], 'judging')
        self.release_vlm.set()
        await until(lambda: self.runtime.scene.work is not None and self.runtime.scene.work.done())
        await self.runtime.step()
        return self.runtime.take_offer() if accept else self.runtime.offer

    async def tts_pcm(self, *args, **kwargs):
        self.tts_calls += 1
        await self.release_tts.wait()
        yield self.pcm

    async def start_notification(self, offer, *, complete_draft=True):
        self.runtime.pending = None
        self.ui.update(mode='connecting')
        await self.runtime.step()
        self.session = asyncio.create_task(run_console_session(
            self.client, self.audio, 60, False, ui=self.ui, proactive=self.runtime,
            notification=offer, session_control=self.controls,
            tts_client=SimpleNamespace(stream_pcm=self.tts_pcm)))
        await until(lambda: any(c.args[0]['type'] == 'response.create'
            for c in self.client.send_event.call_args_list))
        if complete_draft:
            await self.complete_draft()

    async def complete_draft(self):
        request = next(c.args[0] for c in self.client.send_event.call_args_list
            if c.args[0]['type'] == 'response.create')
        draft = dict(id='mock-draft', status='completed', metadata=request['response']['metadata'],
            output=[dict(type='message', content=[dict(type='text', text='모의 일정 준비했어?')])])
        await self.client.events.put(dict(type='response.created', response=draft))
        await self.client.events.put(dict(type='response.done', response=draft))

    async def noise(self):
        await self.audio.input.put(SimpleNamespace(pcm16=b'noise', captured_at=time.time()))
        for event in (
            dict(type='input_audio_buffer.speech_started'),
            dict(type='input_audio_buffer.speech_stopped'),
            dict(type='conversation.item.input_audio_transcription.completed', transcript='주변 소음입니다'),
        ):
            await self.client.events.put(event)
        await until(lambda: self.audio.input.empty() and self.client.events.empty())
        await asyncio.sleep(.02)

    async def assert_no_speech_exit(self, *, state='skipped'):
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[:2], ('sleep', []))
        self.assertEqual(self.ui.state['intervention_state'], state)
        self.assertNotIn('playing', self.ui.trace)
        self.assertFalse(self.audio.queued)
        self.assertEqual(self.audio.get_buffered_output_duration(), 0)
        self.audio.stop.assert_awaited_once()
        self.client.close.assert_awaited_once()
        return result

    async def test_pc_pi_protocol_does_not_enable_robot_confirmation(self):
        await self.runtime.close()
        self.runtime = self.make_runtime()  # Default constructor remains a PC runtime.
        self.assertTrue(self.ui.pi_mode)
        self.assertFalse(self.runtime.robot)
        offer = await self.offer()
        self.assertIsNotNone(offer)
        self.assertFalse(offer.scene_confirmed)
        self.now += 21
        self.camera.add(self.now)
        self.assertFalse(await self.runtime.validate(offer))
        self.assertEqual(self.runtime.validation_reason, '영상 판단 만료')

    async def test_robot_confirms_only_the_accepted_copy(self):
        candidate_offer = await self.offer(accept=False)
        self.assertFalse(candidate_offer.scene_confirmed)
        accepted = self.runtime.take_offer()
        self.assertIsNotNone(accepted)
        self.assertIsNot(accepted, candidate_offer)
        self.assertTrue(accepted.scene_confirmed)
        self.assertFalse(candidate_offer.scene_confirmed)
        self.assertIs(self.runtime.pending, accepted)
        self.assertIsNone(self.runtime.offer)

    async def test_robot_does_not_confirm_expired_candidate(self):
        candidate_offer = await self.offer(accept=False)
        self.now += 21
        self.camera.add(self.now)
        self.assertIsNone(self.runtime.take_offer())
        self.assertFalse(candidate_offer.scene_confirmed)
        self.assertIsNone(self.runtime.pending)

    async def test_accepted_robot_keeps_decision_but_rechecks_presence_and_schedule(self):
        offer = await self.offer()
        self.now += 21
        self.camera.last_scene_change = self.now
        self.camera.add(self.now, signature=200)
        self.assertTrue(await self.runtime.validate(offer))
        for people in (0, 2):
            with self.subTest(people=people):
                self.camera.people = people
                self.camera.add(self.now, signature=200)
                self.assertFalse(await self.runtime.validate(offer))
        self.camera.people = 1
        self.camera.add(self.now, signature=200)
        self.settings['settings_version'] = 2
        self.assertFalse(await self.runtime.validate(offer))
        self.assertEqual(self.runtime.validation_reason, '설정 변경')
        self.settings['settings_version'] = 1
        self.tasks.clear()
        self.assertFalse(await self.runtime.validate(offer))
        self.assertEqual(self.runtime.validation_reason, '일정 변경 또는 만료')

    async def test_robot_noise_during_draft_and_synthesis_does_not_cancel_opening(self):
        offer = await self.offer()
        self.release_tts.clear()
        await self.start_notification(offer, complete_draft=False)
        await self.noise()
        self.assertFalse(self.session.done())
        self.assertEqual(self.ui.state['intervention_state'], 'preparing')
        self.client.send_input_audio.assert_not_awaited()
        self.client.create_response.assert_not_awaited()
        self.api.claim.assert_not_awaited()
        await self.complete_draft()
        await until(lambda: self.tts_calls == 1)
        await self.noise()
        self.client.send_input_audio.assert_not_awaited()
        self.client.create_response.assert_not_awaited()
        self.api.claim.assert_not_awaited()
        self.release_tts.set()
        await until(lambda: self.audio.get_buffered_output_duration() > 0)
        self.assertEqual(self.ui.state['intervention_state'], 'playing')
        await self.runtime.step()
        self.assertEqual(self.ui.state['intervention_state'], 'playing')
        self.api.claim.assert_awaited_once_with(offer.task, offer.settings_version)
        self.audio.finish_playback()
        await until(lambda: self.api.outcome.await_count == 2)
        await until(lambda: self.ui.state['mode'] == 'listening')
        self.assertEqual(self.api.outcome.call_args.args[1], 'completed')
        self.assertEqual(self.ui.state['intervention_state'], 'idle')
        self.assertEqual(self.ui.trace, ['idle', 'collecting', 'judging', 'preparing', 'playing', 'idle'])
        self.assertEqual(self.audio.get_buffered_output_duration(), 0)
        await asyncio.sleep(.25)  # Speaker echo guard expires before a real answer.
        await self.audio.input.put(SimpleNamespace(pcm16=b'answer', captured_at=time.time()))
        await until(lambda: self.client.send_input_audio.await_count == 1)
        self.client.send_input_audio.assert_awaited_once_with(b'answer')
        await self.controls.put('sleep')
        result = await asyncio.wait_for(self.session, 2)
        self.assertEqual(result[1], [{'role': 'assistant', 'text': '모의 일정 준비했어?'}])

    async def test_pc_pi_protocol_keeps_user_priority_during_preparation(self):
        await self.runtime.close()
        self.runtime = self.make_runtime()
        offer = await self.offer()
        await self.start_notification(offer, complete_draft=False)
        await self.audio.input.put(SimpleNamespace(pcm16=b'user', captured_at=time.time()))
        await until(lambda: self.client.send_input_audio.await_count == 1)
        await self.client.events.put(dict(type='input_audio_buffer.speech_started'))
        await until(lambda: self.ui.state.get('proactive') == '사용자 대화 우선')
        self.assertFalse(self.session.done())
        self.assertEqual(self.ui.state['mode'], 'listening')
        self.api.claim.assert_not_awaited()
        self.assertFalse(self.audio.queued)

    async def test_empty_synthesis_exits_without_empty_listening_session(self):
        self.pcm = b''
        await self.start_notification(await self.offer())
        await self.assert_no_speech_exit()
        self.api.claim.assert_not_awaited()
        self.client.create_response.assert_not_awaited()

    async def test_zero_duration_queue_never_marks_playing_and_exits(self):
        self.audio.queue_output_audio = Mock(return_value=0.0)
        await self.start_notification(await self.offer())
        await self.assert_no_speech_exit()
        self.assertEqual(self.api.outcome.call_args.args[1], 'failed')

    async def test_queue_error_exits_without_playing_indicator(self):
        self.audio.queue_output_audio = Mock(side_effect=OSError('synthetic output error'))
        await self.start_notification(await self.offer())
        await self.assert_no_speech_exit(state='error')
        self.assertEqual(self.api.outcome.call_args.args[1], 'failed')

    async def test_final_person_check_after_receipt_still_blocks_confirmed_offer(self):
        offer = await self.offer()
        self.assertTrue(offer.scene_confirmed)
        async def outcome(_delivery, status, *args):
            if status == 'playing':
                self.camera.people = 0
                self.camera.add(self.now)
        self.api.outcome.side_effect = outcome
        await self.start_notification(offer)
        await self.assert_no_speech_exit()
        self.api.claim.assert_awaited_once()
        self.assertEqual([c.args[1] for c in self.api.outcome.call_args_list], ['playing', 'interrupted'])

    async def test_schedule_change_during_synthesis_blocks_confirmed_offer(self):
        offer = await self.offer()
        self.release_tts.clear()
        await self.start_notification(offer)
        await until(lambda: self.tts_calls == 1)
        self.tasks.clear()
        self.release_tts.set()
        await self.assert_no_speech_exit()
        self.api.claim.assert_not_awaited()
        self.assertEqual(self.runtime.validation_reason, '일정 변경 또는 만료')

    async def test_low_score_never_reaches_claim_or_voice(self):
        self.score = .69
        self.assertIsNone(await self.offer())
        self.assertEqual(self.ui.state['intervention_state'], 'skipped')
        self.assertNotIn('playing', self.ui.trace)
        self.api.claim.assert_not_awaited()
        self.assertEqual(self.tts_calls, 0)


if __name__ == '__main__':
    unittest.main()
