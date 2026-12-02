"""Task fallback/followup checks in PostgreSQL TEMP tables, no push/model calls."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import unittest
from threading import Event
from unittest.mock import Mock, patch

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from proactive.policy import candidate, followup_candidate, followup_version, followup_window, mobile_notice_window, task_version
from server import task_notices
from server.proactive_api import create_router

ROOT=Path(__file__).resolve().parents[1]
AT=datetime.fromisoformat('2026-12-03T10:00:00+09:00')


class Frozen(datetime):
    value=AT
    @classmethod
    def now(cls,tz=None):return cls.value.astimezone(tz or timezone.utc)


class NoticePolicyTests(unittest.TestCase):
    def task(self,**kwargs):
        return dict(task_id=1,title='병원',due_date='2026-12-02',due_time='15:00',
                    scheduled_at='2026-12-02T15:00:00+09:00',timezone='Asia/Seoul',status='pending',revision=0)|kwargs

    def test_followup_starts_next_day_nine_and_expires_seven_days_later(self):
        task=self.task();start,end=followup_window(task)
        self.assertEqual(start.isoformat(),'2026-12-03T09:00:00+09:00')
        self.assertEqual(end.isoformat(),'2026-12-10T09:00:00+09:00')
        self.assertIsNone(followup_candidate(task,start-timedelta(microseconds=1)))
        self.assertEqual(followup_candidate(task,start)['kind'],'followup')
        self.assertIsNone(followup_candidate(task,end))
        self.assertNotEqual(followup_version(task),task_version(task))
        self.assertNotEqual(followup_version(task),followup_version(task|{'revision':1}))

    def test_terminal_unresolved_and_exhibition_tasks_are_not_followups(self):
        for changes in ({'status':'completed'},{'status':'cancelled'},{'scheduled_at':None},
                        {'delete_after_delivery':True},{'due_date':None}):
            self.assertIsNone(followup_candidate(self.task(**changes),AT))

    def test_mobile_exact_and_date_only_boundaries_do_not_change_task_time(self):
        start,end=mobile_notice_window(self.task(),{})
        self.assertEqual(start.isoformat(),'2026-12-02T06:00:00+00:00')
        self.assertEqual(end-start,timedelta(minutes=5))
        task=self.task(due_time=None,scheduled_at=None)
        settings=dict(enabled=True,timezone='Asia/Seoul',windows=[
            dict(day=3,start='16:30',end='18:00'),dict(day=3,start='08:40',end='08:42')])
        start,end=mobile_notice_window(task,settings)
        self.assertEqual(start,datetime.fromisoformat('2026-12-02T08:40:00+09:00'))
        self.assertEqual(end-start,timedelta(minutes=2))
        self.assertIsNone(mobile_notice_window(task,settings|{'enabled':False}))
        self.assertIsNone(mobile_notice_window(task,settings|{'windows':[]}))
        late=task|{'updated_at':'2026-12-02T10:00:00+09:00'}
        self.assertEqual(mobile_notice_window(late,settings)[0],datetime.fromisoformat('2026-12-02T16:30:00+09:00'))
        self.assertIsNone(mobile_notice_window(task,settings|{'pause_until':'2026-12-02T18:00:00+09:00'}))
        self.assertIsNone(task['due_time'])

    def test_date_only_uses_schedule_zone_overnight_and_real_dst_minutes(self):
        task=self.task(due_time=None,scheduled_at=None)
        settings=dict(enabled=True,timezone='America/New_York',windows=[dict(day=2,start='22:00',end='01:15')])
        self.assertEqual(mobile_notice_window(task,settings)[0],datetime.fromisoformat('2026-12-02T05:00:00Z'))
        settings['windows']=[dict(day=0,start='02:30',end='03:30')]
        self.assertEqual(mobile_notice_window(task|{'due_date':'2026-03-08'},settings)[0],
                         datetime.fromisoformat('2026-03-08T07:00:00Z'))

    def test_stopped_reconcile_never_acquires_database(self):
        stop=Event();stop.set();connect=Mock(side_effect=AssertionError('database used after stop'))
        result=task_notices.reconcile(connect,now=AT,after_user='previous',stop_event=stop)
        self.assertEqual(result,dict(users=0,created=0,failed=0,next_cursor='previous',stopped=True))
        connect.assert_not_called()

    def test_rollout_keeps_existing_future_tasks_at_exact_deadline_boundary(self):
        cutoff=datetime.fromisoformat('2026-12-02T15:00:00+09:00')
        old=cutoff-timedelta(days=10)
        task=self.task(created_at=old,updated_at=old)
        self.assertFalse(task_notices.rollout_eligible(task,cutoff))
        self.assertTrue(task_notices.rollout_eligible(task,cutoff-timedelta(microseconds=1)))
        self.assertFalse(task_notices.rollout_eligible(task,cutoff+timedelta(microseconds=1)))
        self.assertTrue(task_notices.rollout_eligible(task|{'updated_at':cutoff},cutoff))
        self.assertTrue(task_notices.rollout_eligible(task|{'created_at':cutoff},cutoff))

    def test_date_only_rollout_uses_next_local_midnight_not_start_of_due_day(self):
        old=datetime.fromisoformat('2026-11-01T00:00:00+09:00')
        task=self.task(due_time=None,scheduled_at=None,created_at=old,updated_at=old)
        self.assertTrue(task_notices.rollout_eligible(task,datetime.fromisoformat('2026-12-02T23:59:59+09:00')))
        self.assertFalse(task_notices.rollout_eligible(task,datetime.fromisoformat('2026-12-03T00:00:00+09:00')))
        self.assertFalse(task_notices.rollout_eligible(task,datetime.fromisoformat('2026-12-03T00:00:01+09:00')))


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'),'explicit PostgreSQL TEMP check')
class TaskNoticeDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn=psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'],row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY)')
        for name in ('001_future_tasks.sql','002_proactive.sql','003_reminder_receipts.sql'):
            self.conn.execute((ROOT/'server/migrations'/name).read_text(encoding='utf-8').replace(
                'CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        ddl=(ROOT/'server/migrations/009_immediate_tasks.sql').read_text(encoding='utf-8').split(
            'INSERT INTO session_task_processing',1)[0]
        self.conn.execute(ddl.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        self.migration=(ROOT/'server/migrations/010_task_notices.sql').read_text(encoding='utf-8').replace(
            'CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS')
        self.conn.execute(self.migration)
        for table in ('users','raw_sessions','future_tasks','proactive_settings','proactive_devices',
                      'reminder_deliveries','session_task_processing','task_processing_events',
                      'task_notice_policy','task_mobile_notices','web_push_subscriptions','web_push_attempts'):
            self.assertEqual(self.conn.execute('SELECT relpersistence FROM pg_class WHERE oid=%s::regclass',
                             (table,)).fetchone()['relpersistence'],'t')
        self.conn.execute("INSERT INTO users VALUES('u'),('v')")
        self.conn.execute("INSERT INTO raw_sessions VALUES('source')")
        self.conn.execute('UPDATE task_notice_policy SET activated_at=%s',(AT-timedelta(days=1),))
        self.settings()
        self.conn.execute("INSERT INTO proactive_devices(user_id,device_id,name,last_seen_at) VALUES('u','robot','test',%s)",(AT,))
        @contextmanager
        def connection():
            with self.conn.transaction():yield self.conn
        self.connection=connection
        def auth(user_id:str,x_api_key:str=Header(default='')):
            if x_api_key!=user_id+'-test':raise HTTPException(401,'invalid')
        app=FastAPI();app.include_router(create_router(connection,auth))
        self.client=TestClient(app,headers={'X-API-Key':'u-test'})
        self.addCleanup(self.client.close)
        Frozen.value=AT
        clock=patch('server.proactive_api.datetime',Frozen);clock.start();self.addCleanup(clock.stop)

    def settings(self,**changes):
        from psycopg.types.json import Jsonb
        body=dict(enabled=True,timezone='Asia/Seoul',windows=[dict(day=i,start='00:00',end='24:00') for i in range(7)],pause_until=None)|changes
        self.conn.execute('''INSERT INTO proactive_settings VALUES('u',%s,1)
            ON CONFLICT(user_id) DO UPDATE SET body=EXCLUDED.body''',(Jsonb(body),))

    def task(self,*,due=None,date_only=False,updated=None,user='u',test_only=False):
        due=due or AT
        return self.conn.execute('''INSERT INTO future_tasks(user_id,source_session_id,source_turn_index,source_quote,
            source_key,title,due_date,due_time,scheduled_at,timezone,time_precision,needs_clarification,
            created_at,updated_at,delete_after_delivery)
            VALUES(%s,'source',0,'test schedule',%s,'병원 예약',%s,%s,%s,'Asia/Seoul',%s,%s,%s,%s,%s) RETURNING *''',
            (user,str(due)+str(date_only)+str(user),due.date(),None if date_only else due.time().replace(tzinfo=None),
             None if date_only else due,'date' if date_only else 'minute',date_only,updated or AT,updated or AT,test_only)).fetchone()

    def receipt(self,task,status='failed',kind='reminder'):
        from uuid import uuid4
        version=task_version(task) if kind=='reminder' else followup_version(task)
        return self.conn.execute('''INSERT INTO reminder_deliveries(delivery_id,user_id,task_id,original_task_id,
            task_version,device_id,title,status,notice_kind) VALUES(%s,%s,%s,%s,%s,'robot',%s,%s,%s) RETURNING *''',
            (uuid4().hex,task['user_id'],task['task_id'],task['task_id'],version,task['title'],status,kind)).fetchone()

    def pending(self):
        self.conn.execute("INSERT INTO session_task_processing(session_id,user_id,session_date,enqueue_id) VALUES('source','u','2026-12-03',1)")

    def claim(self,task,kind='followup'):
        return self.client.post('/users/u/reminder-claims',json=dict(device_id='robot',task_id=task['task_id'],
            version=followup_version(task) if kind=='followup' else task_version(task),settings_version=1,kind=kind))

    def test_migration_cutoff_preserves_existing_future_but_not_old_overdue_tasks(self):
        cutoff=task_notices.activation_at(self.conn)
        self.conn.execute(self.migration)
        self.assertEqual(task_notices.activation_at(self.conn),cutoff)
        future=self.task(updated=AT-timedelta(days=2))
        overdue=self.task(due=AT-timedelta(days=2),updated=AT-timedelta(days=3))
        self.assertEqual(len(task_notices.reconcile_user(self.conn,'u',now=AT)),1)
        self.assertEqual(self.conn.execute('SELECT task_id FROM task_mobile_notices').fetchone()['task_id'],future['task_id'])
        self.assertEqual(task_notices.followup_candidates(self.conn,'u',[overdue],AT),[])
        self.conn.execute('UPDATE future_tasks SET revision=revision+1,updated_at=%s WHERE task_id=%s',(AT,overdue['task_id']))
        changed=self.conn.execute('SELECT * FROM future_tasks WHERE task_id=%s',(overdue['task_id'],)).fetchone()
        self.assertEqual(len(task_notices.followup_candidates(self.conn,'u',[changed],AT)),1)
        # Original future plan still qualifies after its deadline without touching updated_at.
        later=AT+timedelta(days=1)
        self.assertEqual(len(task_notices.followup_candidates(self.conn,'u',[future],later)),1)

    def test_existing_date_only_plan_gets_fallback_when_rollout_precedes_local_midnight(self):
        self.task(date_only=True,updated=AT-timedelta(days=5))
        self.conn.execute('UPDATE task_notice_policy SET activated_at=%s',(AT,))
        self.settings(windows=[dict(day=4,start='11:00',end='13:00')])
        self.assertEqual(len(task_notices.reconcile_user(self.conn,'u',now=AT.replace(hour=11))),1)

    def test_mobile_one_notice_at_due_time_then_read_after_dispatch_window(self):
        row=self.task()
        self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=AT-timedelta(seconds=1)),[])
        notice=task_notices.reconcile_user(self.conn,'u',now=AT)[0]
        self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=AT),[])
        self.assertIsNotNone(task_notices.current_notice(self.conn,'u',notice,now=AT,for_send=True))
        self.assertIsNone(task_notices.current_notice(self.conn,'u',notice,now=AT+timedelta(minutes=5),for_send=True))
        self.assertIsNotNone(task_notices.current_notice(self.conn,'u',notice,now=AT+timedelta(hours=1)))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM reminder_deliveries').fetchone()['n'],0)
        self.assertEqual(self.conn.execute('SELECT status FROM future_tasks WHERE task_id=%s',(row['task_id'],)).fetchone()['status'],'pending')

    def test_reconcile_user_pages_do_not_starve_later_users(self):
        self.task();self.task(user='v')
        self.conn.execute("INSERT INTO proactive_settings SELECT 'v',body,version FROM proactive_settings WHERE user_id='u'")
        first=task_notices.reconcile(self.connection,now=AT,max_users=1)
        second=task_notices.reconcile(self.connection,now=AT,max_users=1,after_user=first['next_cursor'])
        end=task_notices.reconcile(self.connection,now=AT,max_users=1,after_user=second['next_cursor'])
        self.assertEqual((first['created'],second['created'],end['users']),(1,1,0))
        self.assertIsNone(end['next_cursor'])

    def test_worker_timeouts_and_failed_account_rollback_do_not_starve_next_account(self):
        from psycopg.errors import LockNotAvailable
        from types import SimpleNamespace
        self.task();self.task(user='v')
        self.conn.execute("INSERT INTO proactive_settings SELECT 'v',body,version FROM proactive_settings WHERE user_id='u'")
        execute=Mock(wraps=self.conn.execute)
        @contextmanager
        def connection():
            with self.conn.transaction():yield SimpleNamespace(execute=execute)
        original=task_notices.reconcile_user
        def account(conn,user_id,**kwargs):
            self.assertEqual(conn.execute('SHOW lock_timeout').fetchone()['lock_timeout'],'1500ms')
            self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()['statement_timeout'],'5s')
            result=original(conn,user_id,**kwargs)
            if user_id=='u':raise LockNotAvailable('private details must not be returned')
            return result
        with patch.object(task_notices,'reconcile_user',side_effect=account):
            result=task_notices.reconcile(connection,now=AT,max_users=2)
        self.assertEqual(result,dict(users=2,created=1,failed=1,next_cursor='v',stopped=False))
        self.assertEqual(self.conn.execute('SELECT user_id FROM task_mobile_notices').fetchall(),[{'user_id':'v'}])
        statements=[call.args[0] for call in execute.call_args_list]
        self.assertEqual(statements[0],"SET LOCAL lock_timeout = '1500ms'")
        self.assertEqual(statements[1],"SET LOCAL statement_timeout = '5000ms'")
        self.assertEqual(statements.count("SET LOCAL lock_timeout = '1500ms'"),3)

    def test_stop_after_one_user_preserves_resume_cursor(self):
        self.task();self.task(user='v')
        self.conn.execute("INSERT INTO proactive_settings SELECT 'v',body,version FROM proactive_settings WHERE user_id='u'")
        stop=Event();original=task_notices.reconcile_user
        def account(conn,user_id,**kwargs):
            result=original(conn,user_id,**kwargs)
            stop.set()
            return result
        with patch.object(task_notices,'reconcile_user',side_effect=account):
            result=task_notices.reconcile(self.connection,now=AT,stop_event=stop)
        self.assertEqual(result,dict(users=1,created=1,failed=0,next_cursor='u',stopped=True))
        stop.clear()
        resumed=task_notices.reconcile(self.connection,now=AT,after_user=result['next_cursor'],stop_event=stop)
        self.assertEqual((resumed['users'],resumed['created'],resumed['next_cursor']),(1,1,None))

    def test_stop_within_user_rolls_back_partial_notices_without_skipping_user(self):
        self.task();stop=Event();original=task_notices.reconcile_user
        def account(conn,user_id,**kwargs):
            original(conn,user_id,**kwargs)
            stop.set()
            task_notices._check_stop(stop)
        with patch.object(task_notices,'reconcile_user',side_effect=account):
            result=task_notices.reconcile(self.connection,now=AT,stop_event=stop)
        self.assertEqual(result,dict(users=0,created=0,failed=0,next_cursor=None,stopped=True))
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM task_mobile_notices').fetchone()['n'],0)

    def test_stale_notice_pages_do_not_hide_a_current_notice(self):
        self.task();notice=task_notices.reconcile_user(self.conn,'u',now=AT)[0]
        self.conn.execute('''INSERT INTO task_mobile_notices(notice_id,user_id,task_id,task_version,title,due_date,
            due_time,timezone,available_at,send_before_at,expires_at,created_at)
            SELECT n.notice_id||g,n.user_id,n.task_id,'retired-'||g,n.title,n.due_date,n.due_time,n.timezone,
                n.available_at,n.send_before_at,n.expires_at,n.created_at+INTERVAL '1 second'
            FROM task_mobile_notices n CROSS JOIN generate_series(1,105) g WHERE notice_id=%s''',(notice,))
        data=task_notices.list_notices(self.conn,'u',now=AT+timedelta(seconds=2))
        self.assertEqual([item['notice_id'] for item in data['items']],[notice])

    def test_send_freshly_rechecks_settings_pending_updates_and_robot_receipt(self):
        task=self.task(date_only=True);notice=task_notices.reconcile_user(self.conn,'u',now=AT)[0]
        self.settings(enabled=False)
        self.assertIsNone(task_notices.current_notice(self.conn,'u',notice,now=AT,for_send=True))
        self.settings();self.pending()
        self.assertIsNone(task_notices.current_notice(self.conn,'u',notice,now=AT,for_send=True))
        self.conn.execute('UPDATE session_task_processing SET completed_at=%s',(AT,))
        self.receipt(task,'completed')
        self.assertIsNone(task_notices.current_notice(self.conn,'u',notice,now=AT,for_send=True))

    def test_date_only_first_open_slot_preserves_unspecified_time(self):
        self.task(date_only=True)
        self.settings(windows=[dict(day=4,start='14:15',end='15:00')])
        first=AT.replace(hour=14,minute=15)
        self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=first-timedelta(seconds=1)),[])
        self.assertEqual(len(task_notices.reconcile_user(self.conn,'u',now=first)),1)
        self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=first+timedelta(seconds=20)),[])
        self.assertIsNone(self.conn.execute('SELECT due_time FROM task_mobile_notices').fetchone()['due_time'])

    def test_queue_respects_off_pause_quiet_pending_updates_and_completed_robot(self):
        task=self.task(date_only=True)
        for changes in ({'enabled':False},{'pause_until':(AT+timedelta(hours=1)).isoformat()},{'windows':[]}):
            self.settings(**changes)
            self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=AT),[])
        self.settings();self.pending()
        self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=AT),[])
        self.conn.execute('UPDATE session_task_processing SET completed_at=%s',(AT,))
        self.receipt(task,'completed')
        self.assertEqual(task_notices.reconcile_user(self.conn,'u',now=AT),[])

    def test_timed_task_sends_at_deadline_without_any_proactive_hours(self):
        self.task(user='v')
        self.assertEqual(task_notices.reconcile(self.connection,now=AT)['created'],1)
        notice=self.conn.execute('SELECT notice_id FROM task_mobile_notices').fetchone()['notice_id']
        self.assertIsNotNone(task_notices.current_notice(self.conn,'v',notice,now=AT,for_send=True))

    def test_failed_robot_can_fallback_and_exhibition_task_is_excluded(self):
        task=self.task();self.receipt(task,'unknown')
        self.task(due=AT+timedelta(minutes=15),test_only=True)
        self.assertEqual(len(task_notices.reconcile_user(self.conn,'u',now=AT)),1)

    def test_notice_reads_auth_scope_seen_dismiss_idempotence_and_quiet_visibility(self):
        self.task();notice=task_notices.reconcile_user(self.conn,'u',now=AT)[0]
        self.settings(enabled=False)
        data=self.client.get('/users/u/task-notices').json()
        self.assertEqual(data['unseen_count'],1)
        self.assertEqual(len(data['items']),1)
        self.assertIsNone(data['items'][0]['seen_at'])
        self.assertEqual(self.client.get('/users/u/task-notices',headers={'X-API-Key':'bad'}).status_code,401)
        path=f'/users/u/task-notices/{notice}'
        first=self.client.post(path+'/seen').json()
        self.assertEqual(first,self.client.post(path+'/seen').json())
        self.assertIsNone(first['dismissed_at'])
        self.assertTrue(self.client.post(path+'/dismiss').json()['dismissed_at'])
        self.assertEqual(self.client.get('/users/u/task-notices').json()['unseen_count'],0)
        self.assertEqual(self.client.post(f'/users/v/task-notices/{notice}/seen',headers={'X-API-Key':'v-test'}).status_code,404)
        self.assertIsNotNone(task_notices.current_notice(self.conn,'u',notice,now=AT,for_send=True))

    def test_mutated_cancelled_and_deleted_notices_are_invalidated(self):
        task=self.task();notice=task_notices.reconcile_user(self.conn,'u',now=AT)[0]
        self.conn.execute('UPDATE future_tasks SET revision=revision+1 WHERE task_id=%s',(task['task_id'],))
        self.assertEqual(self.client.get('/users/u/task-notices').json()['items'],[])
        self.assertEqual(self.client.post(f'/users/u/task-notices/{notice}/seen').status_code,409)
        self.assertIsNone(task_notices.current_notice(self.conn,'u',notice,now=AT,for_send=True))
        self.conn.execute('DELETE FROM future_tasks WHERE task_id=%s',(task['task_id'],))
        self.assertEqual(self.client.get('/users/u/task-notices').json()['items'],[])

    def test_followups_are_opt_in_claim_once_and_retire_delivered_task(self):
        task=self.task(due=AT-timedelta(days=1));self.receipt(task,'failed')
        self.assertEqual(self.client.get('/users/u/proactive-snapshot').json()['candidates'],[])
        values=self.client.get('/users/u/proactive-snapshot?include_followups=true').json()['candidates']
        self.assertEqual(len(values),1);self.assertEqual(values[0]['kind'],'followup')
        delivery=self.claim(task).json()['delivery_id']
        self.assertEqual(self.claim(task).status_code,409)
        for status in ('playing','completed'):
            self.assertEqual(self.client.post(f'/users/u/reminder-deliveries/{delivery}',
                json={'device_id':'robot','status':status}).status_code,200)
        row=self.conn.execute('SELECT * FROM reminder_deliveries WHERE delivery_id=%s',(delivery,)).fetchone()
        self.assertEqual(row['notice_kind'],'followup')
        self.assertIsNone(self.conn.execute('SELECT status FROM future_tasks WHERE task_id=%s',(task['task_id'],)).fetchone())
        self.assertEqual(self.client.get('/users/u/proactive-snapshot?include_followups=true').json()['candidates'],[])

    def test_followup_blocked_by_pending_updates_completed_robot_and_old_rollout(self):
        task=self.task(due=AT-timedelta(days=1));self.pending()
        self.assertEqual(self.claim(task).status_code,409)
        self.assertEqual(self.client.get('/users/u/proactive-snapshot?include_followups=true').json()['candidates'],[])
        self.conn.execute('UPDATE session_task_processing SET completed_at=%s',(AT,))
        self.receipt(task,'completed')
        self.assertEqual(self.claim(task).status_code,409)
        old=self.task(due=AT-timedelta(days=2),updated=AT-timedelta(days=4))
        self.assertEqual(self.claim(old).status_code,409)

    def test_upcoming_unattempted_reminder_outranks_followup_at_claim_and_play(self):
        old=self.task(due=AT-timedelta(days=1))
        delivery=self.claim(old).json()['delivery_id']
        future=self.task(due=AT+timedelta(minutes=20))
        items=self.client.get('/users/u/proactive-snapshot?include_followups=true').json()['candidates']
        self.assertEqual(items[0]['task_id'],future['task_id'])
        self.assertEqual(self.client.post(f'/users/u/reminder-deliveries/{delivery}',
            json={'device_id':'robot','status':'playing'}).status_code,409)
        self.assertEqual(self.claim(old).status_code,409)

    def test_followup_expiry_retains_pending_task(self):
        old=self.task(due=AT-timedelta(days=9))
        self.assertEqual(self.claim(old).status_code,409)
        self.assertEqual(self.conn.execute('SELECT status FROM future_tasks WHERE task_id=%s',(old['task_id'],)).fetchone()['status'],'pending')
