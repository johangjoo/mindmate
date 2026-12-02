import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException, Header
from fastapi.testclient import TestClient
from proactive.policy import candidate
from server.proactive_api import create_router

ROOT = Path(__file__).resolve().parents[1]
AT = datetime.fromisoformat('2026-11-16T20:00:00+09:00')


class Frozen(datetime):
    value = AT
    @classmethod
    def now(cls, tz=None):
        return cls.value.astimezone(tz or timezone.utc)


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit disposable TEMP-table DB check')
class ReceiptDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
        self.conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)  # Entire DDL + fixture rolls back; no production table writes.
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY)')
        for name in ('001_future_tasks.sql','002_proactive.sql'):
            sql = (ROOT/'server/migrations'/name).read_text(encoding='utf-8')
            self.conn.execute(sql.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        migration = (ROOT/'server/migrations/003_reminder_receipts.sql').read_text(encoding='utf-8')
        self.conn.execute(migration)
        self.conn.execute(migration)  # replay must preserve schema/data
        notices=(ROOT/'server/migrations/010_task_notices.sql').read_text(encoding='utf-8')
        self.conn.execute(notices.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        # The delete hook writes an independent tombstone. Shadow its whole
        # table before requests so this fixture can never resolve to public.
        tasks_migration = (ROOT/'server/migrations/009_immediate_tasks.sql').read_text(encoding='utf-8')
        events_sql = tasks_migration[tasks_migration.index('-- task_id deliberately'):
                                    tasks_migration.index('INSERT INTO session_task_processing')]
        self.conn.execute(events_sql.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        for table in ('users','raw_sessions','future_tasks','reminder_deliveries','task_processing_events'):
            self.assertEqual(self.conn.execute('SELECT relpersistence FROM pg_class WHERE oid=%s::regclass',
                                               (table,)).fetchone()['relpersistence'],'t')
        self.conn.execute("INSERT INTO users VALUES ('u'),('other')")
        self.conn.execute("INSERT INTO raw_sessions VALUES ('source')")
        body = dict(enabled=True,timezone='Asia/Seoul',pause_until=None,
                    windows=[dict(day=d,start='00:00',end='24:00') for d in range(7)])
        self.conn.execute("INSERT INTO proactive_settings VALUES ('u',%s,1)",(Jsonb(body),))
        self.conn.execute("INSERT INTO proactive_devices(user_id,device_id,name,last_seen_at) VALUES('u','pc','test',%s)",(AT,))
        self.task_id = self.conn.execute('''INSERT INTO future_tasks(user_id,source_session_id,source_turn_index,
            source_quote,source_key,title,due_date,timezone,time_precision,needs_clarification,
            reminder_not_before,delete_after_delivery)
            VALUES('u','source',0,'오늘 시험','test','fixture only','2026-11-16','Asia/Seoul','date',true,%s,true)
            RETURNING task_id''',(AT,)).fetchone()['task_id']
        @contextmanager
        def conn():
            # Savepoint handles a rejected HTTP request without committing the outer test transaction.
            with self.conn.transaction():
                yield self.conn
        def auth(user_id:str,x_api_key:str=Header(default='')):
            if x_api_key != user_id+'-test':
                raise HTTPException(401,'invalid')
        app = FastAPI(); app.include_router(create_router(conn,auth))
        self.client = TestClient(app,headers={'X-API-Key':'u-test'})
        self.addCleanup(self.client.close)
        self.clock = patch('server.proactive_api.datetime',Frozen)
        self.clock.start(); self.addCleanup(self.clock.stop)
        Frozen.value = AT

    def task(self):
        return self.conn.execute('SELECT * FROM future_tasks WHERE task_id=%s',(self.task_id,)).fetchone()

    def claim(self):
        row = self.task()
        value = dict(device_id='pc',task_id=self.task_id,version=candidate(row,AT)['version'],settings_version=1)
        return self.client.post('/users/u/reminder-claims',json=value)

    def post_status(self,d,status):
        return self.client.post('/users/u/reminder-deliveries/'+d,json=dict(device_id='pc',status=status))

    def receipt(self,d,user='u'):
        return self.client.post('/users/'+user+'/reminder-deliveries/'+d+'/received',headers={'X-API-Key':user+'-test'})

    def test_20_boundary_and_duplicate_claim(self):
        Frozen.value = datetime.fromisoformat('2026-11-16T19:59:59+09:00')
        self.assertEqual(self.claim().status_code,409)
        Frozen.value = AT
        self.assertEqual(self.claim().status_code,200)
        self.assertEqual(self.claim().status_code,409)

    def test_spoken_deletes_once_without_mobile_receipt_and_retains_history(self):
        self.conn.execute('UPDATE future_tasks SET delete_after_delivery=false WHERE task_id=%s',(self.task_id,))
        d = self.claim().json()['delivery_id']
        self.assertEqual(self.receipt(d).status_code,409)
        self.post_status(d,'playing'); self.post_status(d,'completed')
        self.assertIsNone(self.task())
        self.assertIsNone(self.client.get('/users/u/reminder-deliveries').json()[0]['mobile_received_at'])
        self.assertEqual(self.post_status(d,'completed').status_code,200)
        self.assertEqual(self.receipt(d).status_code,200)
        row = self.client.get('/users/u/reminder-deliveries').json()[0]
        self.assertEqual(row['original_task_id'],self.task_id)
        self.assertIsNone(row['task_id'])
        self.assertTrue(row['task_deleted_at']); self.assertTrue(row['mobile_received_at'])
        self.assertEqual(row['title'],'fixture only')
        events = self.conn.execute('SELECT * FROM task_processing_events').fetchall()
        self.assertEqual(len(events),1)
        self.assertEqual((events[0]['user_id'],events[0]['task_id'],events[0]['action']),
                         ('u',self.task_id,'deleted'))
        self.assertEqual(events[0]['source_session_id'],'source')
        self.assertTrue(events[0]['task_snapshot']['deleted'])
        self.assertEqual(events[0]['task_snapshot']['title'],'fixture only')

    def test_tombstone_failure_preserves_task_and_unreceived_delivery(self):
        d=self.claim().json()['delivery_id']
        self.post_status(d,'playing')
        with patch('server.task_processing.record_task_deleted',side_effect=ValueError('fixture failure')):
            with self.assertRaises(ValueError):self.post_status(d,'completed')
        self.assertIsNotNone(self.task())
        row=self.conn.execute('SELECT * FROM reminder_deliveries WHERE delivery_id=%s',(d,)).fetchone()
        self.assertIsNone(row['mobile_received_at'])
        self.assertIsNone(row['task_deleted_at'])
        self.assertEqual(row['status'],'playing')
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM task_processing_events').fetchone()['n'],0)
        self.assertEqual(self.post_status(d,'completed').status_code,200)
        self.assertIsNone(self.task())

    def test_receipt_then_complete_deletes(self):
        d=self.claim().json()['delivery_id']; self.post_status(d,'playing')
        self.receipt(d); self.assertIsNotNone(self.task())
        self.assertEqual(self.post_status(d,'completed').status_code,200)
        self.assertIsNone(self.task())

    def test_interrupted_never_deletes(self):
        d=self.claim().json()['delivery_id']; self.post_status(d,'playing'); self.receipt(d)
        self.post_status(d,'interrupted'); self.assertIsNotNone(self.task())
        self.assertEqual(self.post_status(d,'completed').status_code,409)

    def test_reschedule_during_playback_preserves_the_new_task(self):
        d=self.claim().json()['delivery_id']; self.post_status(d,'playing')
        self.conn.execute("UPDATE future_tasks SET due_date=due_date+1,revision=revision+1 WHERE task_id=%s",(self.task_id,))
        self.assertEqual(self.post_status(d,'completed').status_code,200)
        self.receipt(d); self.assertIsNotNone(self.task())

    def test_legacy_completed_receipt_never_retires_task_on_read_or_retry(self):
        d=self.claim().json()['delivery_id']
        self.conn.execute("UPDATE reminder_deliveries SET status='completed' WHERE delivery_id=%s",(d,))
        self.assertEqual(self.receipt(d).status_code,200)
        self.assertEqual(self.post_status(d,'completed').status_code,200)
        self.assertIsNotNone(self.task())

    def test_receipts_are_authenticated_and_scoped(self):
        d=self.claim().json()['delivery_id']; self.post_status(d,'playing')
        self.assertEqual(self.receipt(d,'other').status_code,404)
        self.assertEqual(self.client.post('/users/u/reminder-deliveries/'+d+'/received',headers={'X-API-Key':'bad'}).status_code,401)
        self.assertIsNotNone(self.task())


class PcReminderTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_gates_and_auto_session(self):
        from pc_test_app.backend import Desk
        from pc_test_app.reminders import DeskReminders
        row=dict(task_id=1,title='fixture',due_date='2026-11-16',timezone='Asia/Seoul',status='pending',reminder_not_before=AT)
        snap=dict(server_time=AT.isoformat(),settings=dict(enabled=True,timezone='Asia/Seoul',settings_version=1,
            windows=[dict(day=1,start='20:00',end='24:00')]),candidates=[candidate(row,AT)])
        api=SimpleNamespace(snapshot=AsyncMock(return_value=snap),heartbeat=AsyncMock(),call=AsyncMock(return_value=[]))
        d=Desk(session_runner=lambda _:asyncio.Event().wait())
        r=DeskReminders(d,api); d.reminders=r
        self.addAsyncCleanup(d.close)
        await r.cycle(); self.assertFalse(d.active)
        d.viewers=1
        await r.cycle(); self.assertFalse(d.active)  # no PIR
        d.present=True; d.scene='study'
        await r.cycle(); self.assertFalse(d.active)
        d.scene='rest'; r.enabled=False
        await r.cycle(); self.assertFalse(d.active)
        r.enabled=True; snap['settings']['enabled']=False
        await r.cycle(); self.assertFalse(d.active)
        snap['settings']['enabled']=True; snap['candidates'][0]['attempted']=True
        await r.cycle(); self.assertFalse(d.active)
        snap['candidates'][0]['attempted']=False
        await r.cycle(); self.assertTrue(d.active)
        self.assertEqual(d.notification.task['task_id'],1)
        first=d.session_task
        await r.cycle(); self.assertIs(d.session_task,first)
        d.present=False
        self.assertIsNotNone(r.gate(d.notification,playing=True))

    async def test_server_failure_invalidates_candidate(self):
        from pc_test_app.backend import Desk
        from pc_test_app.reminders import DeskReminders
        d=Desk(); r=DeskReminders(d,SimpleNamespace(snapshot=AsyncMock(side_effect=OSError())))
        r.snapshot={'old':True}
        with self.assertRaises(OSError): await r.refresh()
        self.assertIsNone(r.snapshot)


if __name__=='__main__': unittest.main()
