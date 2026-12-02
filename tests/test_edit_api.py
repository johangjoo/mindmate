"""Editing transactions against TEMP tables; no paid API or production writes."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from server.edit_api import create_router, TaskEdit, edited_schedule
from server.proactive_api import create_router as proactive_router
from proactive.policy import candidate, task_version

AT = datetime.fromisoformat('2099-11-16T12:00:00+09:00')


class Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return AT.astimezone(tz or timezone.utc)


class ScheduleTests(unittest.TestCase):
    def test_dst_gaps_and_invalid_zone_are_rejected(self):
        for day, clock in [('2026-03-08','02:30'), ('2026-11-01','01:30')]:
            value = TaskEdit(title='fixture', due_date=day, due_time=clock, status='completed', revision=0)
            with self.assertRaises(HTTPException): edited_schedule(value,'America/New_York')
            with self.assertRaises(HTTPException): edited_schedule(value,'invalid')


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table DB check')
class EditDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
        from pgvector.psycopg import register_vector
        self.conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        register_vector(self.conn)
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY)')
        root = Path(__file__).resolve().parents[1]
        for name in ('001_future_tasks.sql','002_proactive.sql','003_reminder_receipts.sql','010_task_notices.sql'):
            self.conn.execute((root/'server/migrations'/name).read_text(encoding='utf-8').replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        # Shadow every new table touched by deletion; never fall through to public.
        ddl = (root/'server/migrations/009_immediate_tasks.sql').read_text(encoding='utf-8').split(
            'INSERT INTO session_task_processing', 1)[0]
        self.conn.execute(ddl.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        for name in ('session_task_processing', 'task_processing_events'):
            self.assertEqual(self.conn.execute('SELECT relpersistence FROM pg_class WHERE oid=%s::regclass',
                (name,)).fetchone()['relpersistence'], 't')
        # Clone metadata columns, never production rows or sequences.
        self.conn.execute('CREATE TEMP TABLE memory_facts (LIKE public.memory_facts INCLUDING DEFAULTS)')
        self.conn.execute('CREATE TEMP TABLE user_memory_sections (LIKE public.user_memory_sections INCLUDING ALL)')
        self.conn.execute("INSERT INTO users VALUES ('u'),('other')")
        self.conn.execute("INSERT INTO raw_sessions VALUES ('source')")
        self.conn.execute("INSERT INTO memory_facts(memory_id,user_id,content,memory_type,domain_tags,importance,scope,summary_for_prompt) VALUES(1,'u','old fixture','preference',ARRAY['general'],0.8,'shared','old summary'),(2,'other','other fixture','preference',ARRAY['general'],0.8,'shared','other summary')")
        self.task_id = self.conn.execute("""INSERT INTO future_tasks(user_id,source_session_id,source_turn_index,source_quote,source_key,title,due_date,timezone,time_precision,needs_clarification)
            VALUES('u','source',0,'2099-11-16 시험','test','fixture','2099-11-16','Asia/Seoul','date',true) RETURNING task_id""").fetchone()['task_id']
        body = dict(enabled=True,timezone='Asia/Seoul',pause_until=None,windows=[dict(day=d,start='00:00',end='24:00') for d in range(7)])
        self.conn.execute("INSERT INTO proactive_settings VALUES('u',%s,1)",(Jsonb(body),))
        self.conn.execute("INSERT INTO proactive_devices(user_id,device_id,name,last_seen_at) VALUES('u','pc','fixture',%s)",(AT,))
        @contextmanager
        def conn():
            with self.conn.transaction(): yield self.conn
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != user_id+'-test': raise HTTPException(401,'invalid')
        from server.character_memory import refresh_memory_sections_after_fact_update
        from server.main import serialize_fact
        self.embed = Mock(return_value=[0.01]*1536)
        self.refresh = Mock(wraps=refresh_memory_sections_after_fact_update)
        app = FastAPI()
        app.include_router(create_router(conn,auth,serialize_fact,self.refresh,self.embed))
        app.include_router(proactive_router(conn,auth))
        self.client = TestClient(app,headers={'X-API-Key':'u-test'},raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        for module in ('server.edit_api','server.proactive_api'):
            clock=patch(module+'.datetime',Frozen); clock.start(); self.addCleanup(clock.stop)

    def fact(self, content='new fixture', expected='old fixture', mid=1):
        return self.client.patch('/users/u/facts/'+str(mid),json=dict(content=content,expected_content=expected))

    def task(self):
        return self.conn.execute('SELECT * FROM future_tasks WHERE task_id=%s',(self.task_id,)).fetchone()

    def edit(self, **changes):
        body=dict(title='postponed',due_date='2099-11-18',due_time=None,status='pending',revision=0)
        body.update(changes)
        return self.client.patch('/users/u/future-tasks/'+str(self.task_id),json=body)

    def claim(self):
        return self.client.post('/users/u/reminder-claims',json=dict(device_id='pc',task_id=self.task_id,version=candidate(self.task(),AT)['version'],settings_version=1)).json()['delivery_id']

    def test_memory_updates_vector_summary_and_real_cache(self):
        r=self.fact(); self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['updated']['content'],'new fixture')
        row=self.conn.execute('SELECT * FROM memory_facts WHERE memory_id=1').fetchone()
        self.assertEqual(row['summary_for_prompt'],'new fixture')
        self.assertAlmostEqual(float(row['embedding'][0]),0.01)
        cache=self.conn.execute("SELECT section_text FROM user_memory_sections WHERE user_id='u' AND section_key='shared'").fetchone()
        self.assertIsNotNone(cache)
        self.assertNotIn('old summary',cache['section_text'])
        self.assertIn('new fixture',cache['section_text'])
        self.assertEqual(self.conn.execute('SELECT content FROM memory_facts WHERE memory_id=2').fetchone()['content'],'other fixture')

    def test_conflict_unchanged_and_other_user_do_not_embed(self):
        self.assertEqual(self.fact(expected='stale').status_code,409)
        self.assertEqual(self.fact(content='old fixture').status_code,200)
        self.assertEqual(self.fact(mid=2).status_code,404)
        self.assertEqual(self.client.patch('/users/u/facts/1',json={},headers={'X-API-Key':'bad'}).status_code,401)
        self.embed.assert_not_called(); self.refresh.assert_not_called()

    def test_embedding_failure_and_cache_failure_leave_original(self):
        self.embed.side_effect=OSError('fixture')
        self.assertEqual(self.fact().status_code,502)
        self.embed.side_effect=None
        self.refresh.side_effect=RuntimeError('fixture cache failure')
        self.assertEqual(self.fact().status_code,500)
        row=self.conn.execute('SELECT content,summary_for_prompt FROM memory_facts WHERE memory_id=1').fetchone()
        self.assertEqual(row,dict(content='old fixture',summary_for_prompt='old summary'))

    def test_cas_rechecks_after_embedding(self):
        def change(_):
            self.conn.execute("UPDATE memory_facts SET content='concurrent' WHERE memory_id=1")
            return [0.01]*1536
        self.embed.side_effect=change
        self.assertEqual(self.fact().status_code,409)
        self.refresh.assert_not_called()

    def test_task_postpone_time_clear_conflict_and_validation(self):
        old=candidate(self.task(),AT)['version']
        r=self.edit(due_time='16:30'); self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['revision'],1)
        self.assertNotEqual(task_version(self.task()),old)
        self.assertEqual(self.task()['scheduled_at'].astimezone(timezone.utc).hour,7)
        self.assertEqual(self.edit().status_code,409)
        r=self.edit(revision=1); self.assertEqual(r.status_code,200,r.text)
        self.assertIsNone(r.json()['scheduled_at']); self.assertEqual(r.json()['time_precision'],'date')
        for changes in [dict(title=' '),dict(due_date=None),dict(due_date='2099-02-30'),dict(due_time='13:30:01'),dict(due_date='2000-01-01')]:
            self.assertEqual(self.edit(revision=2,**changes).status_code,422)
        self.assertEqual(self.edit(revision=2,status='completed',due_date='2000-01-01').status_code,200)

    def test_changed_task_cannot_start_old_claim(self):
        delivery=self.claim()
        self.assertEqual(self.edit().status_code,200)
        r=self.client.post('/users/u/reminder-deliveries/'+delivery,json=dict(device_id='pc',status='playing'))
        self.assertEqual(r.status_code,409)

    def test_delete_retains_history_and_cannot_cross_users(self):
        delivery=self.claim()
        path='/users/u/future-tasks/'+str(self.task_id)
        self.assertEqual(self.client.request('DELETE',path,json=dict(revision=1)).status_code,409)
        self.assertEqual(self.client.request('DELETE',path.replace('/u/','/other/'),json=dict(revision=0),headers={'X-API-Key':'other-test'}).status_code,404)
        self.assertEqual(self.client.request('DELETE',path,json=dict(revision=0)).status_code,200)
        self.assertIsNone(self.task())
        row=self.conn.execute('SELECT * FROM reminder_deliveries WHERE delivery_id=%s',(delivery,)).fetchone()
        self.assertEqual(row['original_task_id'],self.task_id); self.assertIsNone(row['task_id'])
        self.assertEqual(row['status'],'deferred'); self.assertIsNotNone(row['task_deleted_at'])
        r=self.client.post('/users/u/reminder-deliveries/'+delivery,json=dict(device_id='pc',status='playing'))
        self.assertEqual(r.status_code,409)


if __name__=='__main__': unittest.main()
