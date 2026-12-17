"""A recording uses account memory even when the reminder is simulated."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock

from mindmate_app import studio
from mindmate_app.app import ProductWindow
from mindmate_app.conversation import Conversation, _ProductionBackend
from mindmate_app.rehearsal import Rehearsal
from mindmate_app.tests.test_conversation import Backend
from pi_settings import PiSettings

PROFILE = dict(user_name='테스트', robot_name='테스트봇', persona='짧게 반말로')
NEW = dict(type='reset_rehearsal', title='보고서 제출', due='13:00')


class RehearsalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.product_settings = PiSettings(self.root / 'settings.json')
        self.product_settings.save(dict(memory_enabled=True, proactive_frequency='medium'))
        self.ui = w = studio.StudioWindow(self.root)
        self.addAsyncCleanup(w.close)
        w.task = Mock(done=Mock(return_value=False))
        self.backend = Backend()
        self.backend.instructions = _ProductionBackend().instructions
        cfg = SimpleNamespace(output_mode='cosyvoice_tts', memory_user_id='demo_account',
                              profile=SimpleNamespace(voice='default', instructions='fallback'))
        w.engine = Conversation(cfg, w, w.camera, backend=self.backend)
        w.scene = SimpleNamespace(stop=AsyncMock(side_effect=lambda: w.update(auto_enabled=False)))

    async def test_repeated_shoots_reload_account_without_adding_memory(self):
        w, backend = self.ui, self.backend
        self.assertFalse(w.state['memory_enabled'])
        backend.transcript = [dict(role='user', text='이번 촬영에서만 한 말')]
        for i, command in enumerate((None, dict(NEW, memory_enabled=True),
                                     dict(NEW, title='새 일정'), dict(type='leave_rehearsal'))):
            if command:
                await w._pi_command(command)
            self.assertFalse(w.state['memory_enabled'])
            profile = dict(PROFILE, persona=f'모바일 지시사항 {i}', robot_name=f'로봇 {i}')
            backend.mem.context = dict(user=profile, text=f'계정의 기존 기억 {i}')
            await w.engine._conversation()
            self.assertEqual(backend.mem.loaded, i+1)
            self.assertEqual(len(backend.tool_settings), i+1)
            self.assertEqual(backend.mem.saved, [])
            prompt = backend.sessions[-1]['instructions']
            for expected in (profile['persona'], profile['robot_name'], backend.mem.context['text']):
                self.assertIn(expected, prompt)
            for excluded in ('이번 촬영에서만 한 말', 'AVL 트리', '보고서 제출', '새 일정', '시연용 기억'):
                self.assertNotIn(excluded, prompt)
            self.assertEqual(w.state['memory_status'], 'disabled')
        self.assertFalse(w.state['rehearsal_active'])

    async def test_saving_is_independent_of_product_settings_and_alarm(self):
        w = self.ui
        product = ProductWindow(self.root)
        self.addAsyncCleanup(product.close)
        self.assertTrue(product.state['memory_enabled'])
        await w._pi_command(NEW)
        await w._pi_command(dict(type='set_memory_enabled', enabled=True))
        await w._pi_command(dict(NEW, memory_enabled=False))
        self.assertTrue(w.state['memory_enabled'])
        await w.engine._conversation()
        self.assertEqual(len(self.backend.mem.saved), 1)
        await w._pi_command(dict(type='leave_rehearsal'))
        again = studio.StudioWindow(self.root)
        self.addAsyncCleanup(again.close)
        self.assertTrue(again.state['memory_enabled'])
        await w._pi_command(dict(type='set_memory_enabled', enabled=False))
        await w.engine._conversation()
        self.assertEqual(len(self.backend.mem.saved), 1)
        final = studio.StudioWindow(self.root)
        self.addAsyncCleanup(final.close)
        self.assertFalse(final.state['memory_enabled'])
        self.assertEqual(self.product_settings.load(), dict(memory_enabled=True, proactive_frequency='medium'))

    async def test_automatic_alarm_respects_account_document_scope(self):
        w = self.ui
        await w._pi_command(NEW)
        self.backend.mem.context = dict(user=dict(PROFILE, document_search={'use_memory':False, 'documents':[]}),
                                        text='문서 연습')
        await w.engine._conversation(proactive=object(), notification=object())
        self.assertEqual(self.backend.mem.loaded, 1)
        self.assertEqual(self.backend.sessions, [])
        self.assertFalse(self.backend.mem.saved)

    async def test_memory_failure_does_not_substitute_synthetic_context(self):
        await self.ui._pi_command(NEW)
        self.backend.mem.context = None
        await self.ui.engine._conversation()
        self.assertFalse(self.backend.sessions)
        self.assertEqual(self.ui.state['memory_status'], 'error')

    async def test_double_registration_restores_only_delivery(self):
        w = self.ui
        await w._pi_command(NEW)
        old = w.rehearsal.schedule
        old._delivery, old._status = 'played', 'completed'
        w._show_time()
        self.assertTrue(w.state['rehearsal_delivered'])
        w.update(auto_enabled=True)
        await w._pi_command(NEW)
        self.assertFalse(w.state['auto_enabled'])
        self.assertFalse(w.state['rehearsal_delivered'])
        self.assertFalse(w.rehearsal.schedule.attempted)
        self.assertNotEqual(w.rehearsal.schedule.row['revision'], old.row['revision'])

    async def test_invalid_and_busy_leave_current_schedule_intact(self):
        w = self.ui
        await w._pi_command(NEW)
        original = w.rehearsal
        for change in [dict(title='  '),dict(title='bad\nfield'),dict(due='24:00'),dict(due='1:23')]:
            await w._pi_command(dict(NEW,**change))
            self.assertIs(w.rehearsal, original)
        for key,value in [('mode','speaking'),('scene_status','analyzing'),('memory_status','saving')]:
            old = w.state[key]
            w.update(**{key:value})
            with self.assertRaises(ValueError):
                await w._pi_command(NEW)
            w.update(**{key:old})
        self.assertIs(w.rehearsal, original)
        w.scene.stop.assert_awaited_once()

    async def test_only_clock_and_reminder_are_simulated(self):
        r = Rehearsal(today=lambda:date(2026,1,1),clock=lambda:0)
        r.rearm('보고서 제출','13:00')
        self.assertEqual(r.execute('get_current_time',{})['datetime'],'2026-01-01 12:40')
        self.assertEqual(r.execute('list_tasks',{})['future_tasks'][0]['relative_day'],'오늘')
        self.assertNotIn('relative_day',r.schedule.row)
        r.rearm('새 마감','00:10')
        self.assertEqual(r.execute('get_current_time',{})['datetime'],'2026-01-01 23:50')
        self.assertEqual(r.execute('list_tasks',{'task_date':'2026-01-01'})['future_tasks'],[])
        task = r.execute('list_tasks',{})['future_tasks'][0]
        self.assertEqual((task['title'],task['relative_day']),('새 마감','내일'))
        for name in ('get_user_profile','recall_memory','list_diaries','search_documents'):
            self.assertFalse(r.execute(name,{})['ok'])
