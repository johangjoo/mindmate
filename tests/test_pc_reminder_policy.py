"""PC reminder policy integration: synthetic server data, no devices or APIs."""
import asyncio
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from pc_test_app.backend import Desk
from pc_test_app.reminders import DeskReminders, configured
from proactive.policy import candidate
from proactive.runtime import Offer


NOW=datetime.fromisoformat('2026-12-01T15:00:00+09:00')


def snapshot():
    task=dict(task_id=7,title='합성 일정',status='pending',timezone='Asia/Seoul',
              due_date='2026-12-01',scheduled_at='2026-12-01T17:00:00+09:00')
    return dict(server_time=NOW.isoformat(),settings=dict(enabled=True,timezone='Asia/Seoul',
                settings_version=1,windows=[dict(day=2,start='00:00',end='24:00')]),
                candidates=[candidate(task,NOW)])


def followup():
    return dict(kind='followup',task_id=8,version='synthetic-followup-version',title='지난 합성 일정',
                due_date='2026-11-30',due_time=None,timezone='Asia/Seoul',revision=0,
                reminder_start_at='2026-12-01T09:00:00+09:00',expires_at='2026-12-08T09:00:00+09:00')


class PcReminderPolicyTests(unittest.IsolatedAsyncioTestCase):
    def setup_runtime(self):
        desk=Desk(session_runner=lambda _:asyncio.Event().wait())
        desk.viewers=1
        desk.present=True
        desk.scene='rest'
        payload=snapshot()
        api=SimpleNamespace(snapshot=AsyncMock(side_effect=lambda:deepcopy(payload)),
                            heartbeat=AsyncMock(),call=AsyncMock(return_value=[]))
        runtime=DeskReminders(desk,api)
        runtime.clock=lambda:100.0
        desk.reminders=runtime
        self.addAsyncCleanup(desk.close)
        return desk,runtime,payload

    async def test_configured_client_opts_in_and_claims_followup_purpose(self):
        desk=Desk()
        desk._config=SimpleNamespace(memory_server_url='https://example.invalid',
                                     memory_user_id='fixture-user',memory_api_key='fixture-key')
        runtime=configured(desk)
        runtime.api.call=AsyncMock(return_value={})
        await runtime.api.snapshot()
        runtime.api.call.assert_awaited_once_with('/proactive-snapshot?include_followups=true')
        runtime.api.call.reset_mock()
        task=followup()
        await runtime.api.claim(task,3)
        runtime.api.call.assert_awaited_once_with('/reminder-claims','POST',dict(
            device_id='pc-test-fixture-user',task_id=8,version=task['version'],kind='followup',settings_version=3))

    async def test_user_conversation_started_during_snapshot_has_priority(self):
        desk,runtime,payload=self.setup_runtime()
        async def refreshed():
            desk.start_session()
            return deepcopy(payload)
        runtime.api.snapshot.side_effect=refreshed
        await runtime.cycle()
        self.assertTrue(desk.active)
        self.assertIsNone(desk.notification)
        self.assertEqual(runtime.decision,'대화 중 · 추가 알림 보류')
        self.assertEqual(runtime.next_start,0)

    async def test_settings_changed_before_speech_reject_prepared_offer(self):
        desk,runtime,payload=self.setup_runtime()
        await runtime.refresh()
        offer=Offer(deepcopy(payload['candidates'][0]),1,100,[],desk.ui.character_id)
        self.assertIsNone(runtime.gate(offer))
        payload['settings']['settings_version']=2
        self.assertFalse(await runtime.validate(offer))
        self.assertFalse(desk.active)

    async def test_playback_ignores_scene_only_and_still_requires_presence_and_current_task(self):
        desk,runtime,payload=self.setup_runtime()
        await runtime.refresh()
        offer=Offer(deepcopy(payload['candidates'][0]),1,100,[],desk.ui.character_id)
        desk.scene='study'
        self.assertIsNotNone(runtime.gate(offer))
        self.assertIsNone(runtime.gate(offer,playing=True))
        desk.present=False
        self.assertIsNotNone(runtime.gate(offer,playing=True))
        desk.present=True
        payload['candidates']=[]
        self.assertFalse(await runtime.validate(offer,playing=True))

    async def test_upcoming_reminder_wins_even_if_followup_arrives_first(self):
        desk,runtime,payload=self.setup_runtime()
        payload['candidates'].insert(0,followup())
        await runtime.cycle()
        self.assertEqual(desk.notification.task['task_id'],7)
        self.assertEqual(desk.notification.task.get('kind','reminder'),'reminder')

    async def test_past_task_uses_server_followup_window_and_starts_one_question(self):
        desk,runtime,payload=self.setup_runtime()
        payload['candidates']=[followup()]
        await runtime.cycle()
        self.assertTrue(desk.active)
        self.assertEqual(desk.notification.task['kind'],'followup')
        self.assertIsNone(runtime.gate(desk.notification))
        self.assertEqual(runtime.decision,'조건 충족 · 후속 질문 준비')
        first=desk.session_task
        await runtime.cycle()
        self.assertIs(desk.session_task,first)

    async def test_unknown_kind_and_invalid_windows_never_start_speech(self):
        for changes in ({'kind':'unknown'},{'kind':None},{'expires_at':NOW.isoformat()},
                        {'reminder_start_at':'2026-12-02T09:00:00+09:00'},
                        {'expires_at':'not-a-time'}):
            with self.subTest(changes=changes):
                desk,runtime,payload=self.setup_runtime()
                payload['candidates']=[followup()|changes]
                await runtime.cycle()
                self.assertFalse(desk.active)

    async def test_old_candidate_without_kind_remains_a_reminder(self):
        desk,runtime,payload=self.setup_runtime()
        payload['candidates'][0].pop('kind',None)
        await runtime.cycle()
        self.assertEqual(desk.notification.task['task_id'],7)
        self.assertIsNone(runtime.gate(desk.notification))

    async def test_same_version_cannot_match_different_task_or_purpose(self):
        for changes in ({'kind':'reminder'},{'task_id':9}):
            with self.subTest(changes=changes):
                desk,runtime,payload=self.setup_runtime()
                original=followup()
                payload['candidates']=[original|changes]
                await runtime.refresh()
                offer=Offer(original,1,100,[],desk.ui.character_id)
                self.assertIsNotNone(runtime.gate(offer))

    async def test_new_reminder_blocks_prepared_followup_but_not_current_playback(self):
        desk,runtime,payload=self.setup_runtime()
        imminent=payload['candidates'][0]
        payload['candidates']=[followup()]
        await runtime.refresh()
        offer=Offer(followup(),1,100,[],desk.ui.character_id)
        self.assertIsNone(runtime.gate(offer))
        payload['candidates'].append(imminent)
        self.assertFalse(await runtime.validate(offer))
        self.assertEqual(runtime.gate(offer),'다가오는 일정 알림 우선')
        self.assertIsNone(runtime.gate(offer,playing=True))
        payload['candidates'][-1]['attempted']=True
        self.assertTrue(await runtime.validate(offer))

    async def test_followup_attempt_receipt_prevents_repeat_after_session_ends(self):
        desk,runtime,payload=self.setup_runtime()
        payload['candidates']=[followup()]
        await runtime.cycle()
        desk.session_task.cancel()
        await asyncio.gather(desk.session_task,return_exceptions=True)
        payload['candidates'][0]['attempted']=True
        runtime.next_start=0
        await runtime.cycle()
        self.assertFalse(desk.active)

    async def test_claimed_own_followup_still_passes_playback_validation(self):
        desk,runtime,payload=self.setup_runtime()
        payload['candidates']=[followup()|dict(attempted=True)]
        await runtime.refresh()
        offer=Offer(followup(),1,100,[],desk.ui.character_id)
        self.assertIsNone(runtime.gate(offer))
        self.assertIsNone(runtime.gate(offer,playing=True))

    async def test_followup_retry_delay_never_blocks_new_upcoming_reminder(self):
        desk,runtime,payload=self.setup_runtime()
        imminent=payload['candidates'][0]
        payload['candidates']=[followup()]
        await runtime.cycle()
        self.assertEqual(runtime.next_followup_start,160)
        self.assertEqual(runtime.next_start,0)
        desk.session_task.cancel()
        await asyncio.gather(desk.session_task,return_exceptions=True)
        # A preparation failure before claim must not cause rapid followup retries.
        await runtime.cycle()
        self.assertFalse(desk.active)
        self.assertEqual(runtime.decision,'연결 재시도 대기')
        payload['candidates'].append(imminent)
        await runtime.cycle()
        self.assertTrue(desk.active)
        self.assertEqual(desk.notification.task['task_id'],7)
        self.assertEqual(runtime.next_start,160)
        self.assertEqual(runtime.next_followup_start,160)


if __name__=='__main__':unittest.main()
