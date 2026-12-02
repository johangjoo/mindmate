"""Notebook reminder selection and gates using synthetic state and mocked APIs."""
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from pc_test_app.reminders import DeskReminders
from proactive.playback import play_reminder
from proactive.runtime import Offer


NOW = datetime.fromisoformat('2026-12-01T12:00:00+09:00')


def candidate(task_id=1, *, kind='reminder', expires=3600, starts=-3600, version=None):
    return dict(task_id=task_id, title='synthetic task', due_date='2026-12-01',
                due_time='13:00', timezone='Asia/Seoul', kind=kind,
                version=version or f'v{task_id}', attempted=False,
                reminder_start_at=(NOW+timedelta(seconds=starts)).isoformat(),
                expires_at=(NOW+timedelta(seconds=expires)).isoformat())


def task(task_id=1, *, offset=3600, status='pending'):
    due = NOW+timedelta(seconds=offset)
    return dict(task_id=task_id, title='synthetic task', due_date=due.date().isoformat(),
                due_time=due.strftime('%H:%M'), scheduled_at=due.isoformat(),
                timezone='Asia/Seoul', status=status,
                reminder_not_before=(due-timedelta(hours=48)).isoformat(),
                delete_after_delivery=False)


class NotebookFollowupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 100.0
        self.snap = dict(server_time=NOW.isoformat(),
            settings=dict(enabled=True, timezone='Asia/Seoul', settings_version=1,
                          windows=[dict(day=day, start='00:00', end='24:00') for day in range(7)]),
            candidates=[])
        self.task_rows, self.deliveries = [], []
        async def call(path):
            if path == '/future-tasks?limit=500':
                return self.task_rows
            if path == '/reminder-deliveries':
                return self.deliveries
            raise AssertionError('Unexpected endpoint')
        self.api = SimpleNamespace(snapshot=AsyncMock(side_effect=lambda: deepcopy(self.snap)),
            heartbeat=AsyncMock(), call=AsyncMock(side_effect=call))
        self.desk = SimpleNamespace(ui=SimpleNamespace(character_id='study', state={'mode':'idle'}),
            diagnostic=False, viewers=1, present=True, camera_source='simulated', scene='rest',
            active=False, output='cosyvoice_tts', manual_start_pending=False, voice_operation=False,
            analysis=SimpleNamespace(action_gate=Mock(return_value=None)),
            record=Mock(), start_session=Mock(return_value=True), logs=[])
        self.runtime = DeskReminders(self.desk, self.api)
        self.runtime.clock = lambda: self.now
        self.addAsyncCleanup(self.runtime.close)

    def offer(self, row):
        return Offer(row, 1, self.now, [], 'study')

    async def test_retains_past_and_future_pending_with_original_fields(self):
        past, future = task(1, offset=-3600), task(2)
        past['delete_after_delivery'] = True
        date_only = dict(task(3, offset=-86400), due_time=None, scheduled_at=None)
        self.task_rows = [past, future, date_only, task(4, status='completed'),
                          task(5, status='cancelled'), None, {'status':'pending'},
                          dict(task(6), timezone='invalid-zone')]
        await self.runtime.cycle()
        self.assertEqual([row['task_id'] for row in self.runtime.tasks], [1, 2, 3])
        self.assertEqual([row['overdue'] for row in self.runtime.tasks], [True, False, True])
        for row, original in zip(self.runtime.tasks, (past, future, date_only)):
            for key in ('title', 'due_date', 'due_time', 'scheduled_at', 'timezone',
                        'reminder_not_before', 'delete_after_delivery'):
                self.assertEqual(row[key], original[key])
            self.assertEqual(row['status'], 'pending')
        self.desk.start_session.assert_not_called()

    async def test_overdue_boundary_is_exact_server_time(self):
        self.task_rows = [task(1, offset=0), task(2, offset=1)]
        await self.runtime.cycle()
        self.assertEqual([row['overdue'] for row in self.runtime.tasks], [True, False])

    async def test_future_reminders_precede_followups_and_nearest_expiry_wins(self):
        self.snap['candidates'] = [candidate(1, kind='followup', expires=60),
                                   candidate(2, expires=3600), candidate(3, expires=600)]
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_args.args[0].task['task_id'], 3)
        self.assertEqual(self.runtime.next_start, 160)

    async def test_missing_kind_is_legacy_reminder(self):
        legacy = candidate(1); legacy.pop('kind')
        self.snap['candidates'] = [candidate(2, kind='followup', expires=60), legacy]
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_args.args[0].task, legacy)

    async def test_followup_is_only_taken_from_server_candidates(self):
        self.task_rows = [task(1, offset=-86400)]
        await self.runtime.cycle()
        self.desk.start_session.assert_not_called()
        self.snap['candidates'] = [candidate(1, kind='followup')]
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_args.args[0].task['kind'], 'followup')

    async def test_attempted_expired_not_started_unknown_and_malformed_are_skipped(self):
        missing_start = candidate(7, kind='followup')
        missing_start.pop('reminder_start_at')
        self.snap['candidates'] = [dict(candidate(1), attempted=True), candidate(2, expires=0),
            candidate(3, starts=1), candidate(4, kind='unexpected'), None, {},
            dict(candidate(5), expires_at='bad'), missing_start, candidate(6, kind='followup')]
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_args.args[0].task['task_id'], 6)

    async def test_offer_identity_is_task_id_version_and_kind(self):
        row = candidate(1, kind='followup')
        for changed in (dict(row, task_id=2), dict(row, version='different'), dict(row, kind='reminder')):
            self.snap['candidates'] = [changed]
            await self.runtime.refresh()
            self.assertEqual(self.runtime.gate(self.offer(row)), '일정 변경 또는 만료')
        legacy = candidate(1); legacy.pop('kind')
        self.snap['candidates'] = [candidate(1)]
        await self.runtime.refresh()
        self.assertIsNone(self.runtime.gate(self.offer(legacy)))

    async def test_new_future_reminder_defers_preparation_but_does_not_interrupt_playing(self):
        followup = candidate(1, kind='followup')
        self.snap['candidates'] = [followup]
        await self.runtime.refresh()
        offer = self.offer(followup)
        self.assertIsNone(self.runtime.gate(offer))
        self.snap['candidates'].append(candidate(2))
        await self.runtime.refresh()
        self.assertIsNotNone(self.runtime.gate(offer))
        self.assertIsNone(self.runtime.gate(offer, playing=True))
        self.snap['candidates'][1]['attempted'] = True
        await self.runtime.refresh()
        self.assertIsNone(self.runtime.gate(offer))

    async def test_manual_start_and_voice_operation_block_automatic_start(self):
        self.snap['candidates'] = [candidate(1, kind='followup')]
        for field in ('manual_start_pending', 'voice_operation'):
            setattr(self.desk, field, True)
            await self.runtime.cycle()
            self.desk.start_session.assert_not_called()
            self.assertIsNotNone(self.runtime.gate())
            setattr(self.desk, field, False)

    async def test_missing_optional_desk_flags_are_compatible(self):
        del self.desk.manual_start_pending
        del self.desk.voice_operation
        self.snap['candidates'] = [candidate(1)]
        await self.runtime.cycle()
        self.desk.start_session.assert_called_once()

    async def test_rejected_start_has_no_success_log_or_retry_throttle(self):
        self.snap['candidates'] = [candidate(1)]
        self.desk.start_session.return_value = False
        await self.runtime.cycle()
        self.desk.start_session.assert_called_once()
        self.desk.record.assert_not_called()
        self.assertEqual(self.runtime.next_start, 0)
        self.assertNotEqual(self.runtime.decision, '조건 충족 · 알림 준비')

    async def test_old_mock_start_return_remains_compatible(self):
        self.snap['candidates'] = [candidate(1)]
        self.desk.start_session.return_value = None
        await self.runtime.cycle()
        self.assertEqual(self.runtime.decision, '조건 충족 · 알림 준비')

    async def test_active_diagnostic_disabled_presence_and_scene_gates_are_preserved(self):
        self.snap['candidates'] = [candidate(1)]
        for field, value in (('active', True), ('diagnostic', True), ('present', False),
                             ('viewers', 0), ('scene', 'study')):
            original = getattr(self.desk, field)
            setattr(self.desk, field, value)
            await self.runtime.cycle()
            self.desk.start_session.assert_not_called()
            setattr(self.desk, field, original)
        self.runtime.enabled = False
        await self.runtime.cycle()
        self.desk.start_session.assert_not_called()

    async def test_real_camera_ysi_gate_still_blocks_preparation(self):
        self.snap['candidates'] = [candidate(1, kind='followup')]
        self.desk.camera_source = 'real'
        self.desk.analysis.action_gate.return_value = 'synthetic YSI gate'
        await self.runtime.cycle()
        self.desk.start_session.assert_not_called()
        self.assertEqual(self.runtime.decision, 'synthetic YSI gate')
        offer = self.offer(self.snap['candidates'][0])
        self.assertIsNone(self.runtime.gate(offer, playing=True))

    async def test_no_repeat_after_server_marks_followup_attempted(self):
        followup = candidate(1, kind='followup')
        self.snap['candidates'] = [followup]
        await self.runtime.cycle()
        self.desk.start_session.assert_called_once()
        followup['attempted'] = True
        self.now += 61
        await self.runtime.cycle()
        self.desk.start_session.assert_called_once()

    async def test_followup_throttle_does_not_delay_new_future_reminder(self):
        followup = candidate(1, kind='followup')
        self.snap['candidates'] = [followup]
        await self.runtime.cycle()
        self.assertEqual(self.runtime.next_followup_start, 160)
        self.assertEqual(self.runtime.next_start, 0)
        followup['attempted'] = True
        self.snap['candidates'].append(candidate(2))
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_count, 2)
        self.assertEqual(self.desk.start_session.call_args.args[0].task['task_id'], 2)

    async def test_reminder_and_followup_throttles_are_independent(self):
        reminder = candidate(1)
        self.snap['candidates'] = [reminder]
        await self.runtime.cycle()
        self.assertEqual(self.runtime.next_start, 160)
        self.assertEqual(self.runtime.next_followup_start, 0)
        reminder['attempted'] = True
        self.snap['candidates'].append(candidate(2, kind='followup'))
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_count, 2)
        await self.runtime.cycle()
        self.assertEqual(self.desk.start_session.call_count, 2)

    async def test_claimed_offer_still_validates_when_server_marks_it_attempted(self):
        followup = candidate(1, kind='followup')
        self.snap['candidates'] = [dict(followup, attempted=True)]
        await self.runtime.refresh()
        self.assertIsNone(self.runtime.gate(self.offer(followup)))
        self.assertIsNone(self.runtime.gate(self.offer(followup), playing=True))

    async def test_full_mock_followup_claim_playback_keeps_pending_and_suppresses_next_question(self):
        followup = candidate(1, kind='followup')
        self.snap['candidates'] = [followup]
        self.task_rows = [task(1, offset=-86400)]

        async def claim(row, settings_version):
            self.assertEqual(row['kind'], 'followup')
            followup['attempted'] = True  # Synthetic durable server receipt, no user response.
            return {'delivery_id': 'synthetic', 'kind': 'followup'}

        self.api.claim = AsyncMock(side_effect=claim)
        self.api.outcome = AsyncMock()
        async def stream(*args, **kwargs):
            yield b'pcm'
        audio = Mock(get_buffered_output_duration=Mock(return_value=0))
        completed = AsyncMock()
        await self.runtime.cycle()
        offer = self.desk.start_session.call_args.args[0]
        await play_reminder(self.runtime, offer, SimpleNamespace(stream_pcm=stream), audio,
                            'study', Mock(), completed)
        self.api.claim.assert_awaited_once()
        self.api.outcome.assert_any_await('synthetic', 'playing')
        self.api.outcome.assert_any_await('synthetic', 'completed', None)
        audio.queue_output_audio.assert_called_once_with(b'pcm')
        completed.assert_awaited_once()
        self.assertEqual(self.runtime.tasks[0]['status'], 'pending')
        self.now += 61
        await self.runtime.cycle()
        self.desk.start_session.assert_called_once()
        restarted = DeskReminders(self.desk, self.api)
        restarted.clock = lambda: self.now
        await restarted.cycle()
        self.desk.start_session.assert_called_once()
        self.assertEqual(restarted.tasks[0]['status'], 'pending')

    async def test_user_session_starting_during_refresh_wins(self):
        self.snap['candidates'] = [candidate(1, kind='followup')]
        async def refresh():
            self.desk.active = True
            return deepcopy(self.snap)
        self.api.snapshot.side_effect = refresh
        await self.runtime.cycle()
        self.desk.start_session.assert_not_called()
        self.assertEqual(self.runtime.decision, '대화 중 · 추가 알림 보류')
        self.assertEqual(self.runtime.next_followup_start, 0)


if __name__ == '__main__':
    unittest.main()
