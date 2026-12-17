"""Opt-in ownership and durable dispatch checks in shadow PostgreSQL TEMP tables."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from proactive.policy import task_version
from server import task_notices, web_push as push
from test_web_push import ENDPOINT, keys, settings


ROOT=Path(__file__).resolve().parents[1]
NOW=datetime(2026,12,3,1,tzinfo=timezone.utc)


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'),'explicit PostgreSQL TEMP check')
class PushDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn=psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'],row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY)')
        for name in ('001_future_tasks.sql','002_proactive.sql','003_reminder_receipts.sql',
                     '009_immediate_tasks.sql','010_task_notices.sql'):
            ddl=(ROOT/'server/migrations'/name).read_text(encoding='utf-8')
            if name.startswith('009'):ddl=ddl.split('INSERT INTO session_task_processing',1)[0]
            self.conn.execute(ddl.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        for table in ('users','raw_sessions','future_tasks','proactive_settings','proactive_devices',
                      'reminder_deliveries','session_task_processing','task_processing_events',
                      'task_notice_policy','task_mobile_notices','web_push_subscriptions','web_push_attempts'):
            self.assertEqual(self.conn.execute('SELECT relnamespace=pg_my_temp_schema() AS safe FROM pg_class WHERE oid=%s::regclass',
                                              (table,)).fetchone()['safe'],True)
        self.conn.execute("INSERT INTO users VALUES('u'),('v')")
        self.conn.execute("INSERT INTO raw_sessions VALUES('source')")
        self.conn.execute('UPDATE task_notice_policy SET activated_at=%s',(NOW-timedelta(days=1),))
        policy=dict(enabled=True,timezone='Asia/Seoul',windows=[dict(day=i,start='00:00',end='24:00') for i in range(7)],pause_until=None)
        self.conn.execute("INSERT INTO proactive_settings VALUES('u',%s,1),('v',%s,1)",(Jsonb(policy),Jsonb(policy)))
        self.conn.commit()
        @contextmanager
        def connection():
            with self.conn.transaction():yield self.conn
        self.connection=connection
        def authenticate(user_id:str,x_api_key:str=Header(default='')):
            if x_api_key!=user_id+'-test':raise HTTPException(401,'invalid')
        app=FastAPI();app.include_router(push.create_router(connection,authenticate))
        self.client=TestClient(app,headers={'X-API-Key':'u-test'});self.addCleanup(self.client.close)
        self.settings=patch.object(push,'load_settings',return_value=settings());self.settings.start();self.addCleanup(self.settings.stop)
        self.payload={'endpoint':ENDPOINT,'keys':keys()}

    def subscribe(self,user='u',endpoint=None):
        payload=self.payload|({'endpoint':endpoint} if endpoint else {})
        response=self.client.post('/users/'+user+'/push-subscriptions',json=payload,headers={'X-API-Key':user+'-test'})
        self.assertEqual(response.status_code,200,response.text)
        with self.connection() as conn:
            conn.execute('UPDATE web_push_subscriptions SET created_at=%s WHERE user_id=%s',(NOW-timedelta(minutes=5),user))
        return response

    def make_notice(self,user='u',minutes=0):
        due=NOW+timedelta(minutes=minutes)
        with self.connection() as conn:
            task=conn.execute('''INSERT INTO future_tasks(user_id,source_session_id,source_turn_index,source_quote,source_key,title,due_date,due_time,scheduled_at,
                timezone,time_precision,needs_clarification,created_at,updated_at)
                VALUES(%s,'source',0,'synthetic schedule',%s,'private medical title',%s,%s,%s,'Asia/Seoul','minute',FALSE,%s,%s) RETURNING *''',
                (user,str(due)+user,due.date(),due.time().replace(tzinfo=None),due,NOW,NOW)).fetchone()
            notice=task_notices.reconcile_user(conn,user,now=NOW)[0]
        return task,notice

    def test_auth_and_readiness_do_not_expose_keys(self):
        self.assertEqual(self.client.get('/users/v/push-config').status_code,401)
        response=self.client.get('/users/u/push-config')
        self.assertEqual(response.status_code,200)
        self.assertEqual(set(response.json()),{'enabled','public_key'})
        self.assertTrue(response.json()['enabled'])
        with patch.object(push,'load_settings',side_effect=push.PushConfigurationError('key_invalid')):
            self.assertEqual(self.client.get('/users/u/push-config').json(),{'enabled':False,'public_key':None})

    def test_disabled_config_still_allows_own_status_and_release(self):
        self.subscribe()
        with patch.object(push,'load_settings',side_effect=push.PushConfigurationError('disabled')):
            self.assertEqual(self.client.post('/users/u/push-subscriptions',json=self.payload).status_code,503)
            self.assertTrue(self.client.post('/users/u/push-subscription-status',json={'endpoint':ENDPOINT}).json()['subscribed'])
            self.assertEqual(self.client.request('DELETE','/users/u/push-subscriptions',json={'endpoint':ENDPOINT}).status_code,200)
            self.assertFalse(self.client.post('/users/u/push-subscription-status',json={'endpoint':ENDPOINT}).json()['subscribed'])

    def test_endpoint_ownership_cannot_move_until_old_owner_releases(self):
        self.subscribe()
        response=self.client.post('/users/v/push-subscriptions',json=self.payload,headers={'X-API-Key':'v-test'})
        self.assertEqual(response.status_code,409)
        self.assertNotIn('user_id',response.text)
        self.client.request('DELETE','/users/v/push-subscriptions',json={'endpoint':ENDPOINT},headers={'X-API-Key':'v-test'})
        self.assertTrue(self.client.post('/users/u/push-subscription-status',json={'endpoint':ENDPOINT}).json()['subscribed'])
        self.client.request('DELETE','/users/u/push-subscriptions',json={'endpoint':ENDPOINT})
        self.subscribe('v')
        rows=self.conn.execute('SELECT user_id,active,released_at FROM web_push_subscriptions ORDER BY user_id').fetchall()
        self.assertEqual(len(rows),2);self.assertFalse(rows[0]['active']);self.assertTrue(rows[1]['active'])

    def test_repeat_registration_does_not_multiply_subscriptions(self):
        self.subscribe();self.subscribe()
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM web_push_subscriptions').fetchone()['n'],1)
        self.assertEqual(self.conn.execute('SELECT revision FROM web_push_subscriptions').fetchone()['revision'],0)

    def test_success_is_at_most_once_and_keeps_notice_and_task_unread(self):
        self.subscribe();task,notice=self.make_notice();sender=Mock(return_value=201)
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['sent'],1)
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        sender.assert_called_once()
        self.assertEqual(self.conn.execute('SELECT state FROM web_push_attempts').fetchone()['state'],'sent')
        self.assertIsNone(self.conn.execute('SELECT seen_at FROM task_mobile_notices').fetchone()['seen_at'])
        self.assertEqual(self.conn.execute('SELECT status FROM future_tasks').fetchone()['status'],'pending')

    def test_unknown_timeout_is_never_retried(self):
        self.subscribe();self.make_notice();sender=Mock(side_effect=TimeoutError('private-token-must-not-log'))
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['unknown'],1)
        push.run_push_once(self.connection,now=NOW,send_fn=sender)
        sender.assert_called_once()

    def test_provider_expiry_deactivates_but_does_not_release_ownership(self):
        for status in (404,410):
            with self.subTest(status=status):
                self.subscribe(endpoint=ENDPOINT+str(status));self.make_notice(minutes=-1 if status==404 else 0)
                sender=Mock(return_value=status)
                self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['expired'],1)
        rows=self.conn.execute('SELECT active,released_at FROM web_push_subscriptions').fetchall()
        self.assertTrue(all(not row['active'] and row['released_at'] is None for row in rows))

    def test_no_subscriptions_no_old_backlog_and_stopped_worker_send_nothing(self):
        self.make_notice();sender=Mock()
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        self.subscribe()
        self.conn.execute('UPDATE web_push_subscriptions SET created_at=%s',(NOW+timedelta(seconds=1),));self.conn.commit()
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        event=threading.Event();event.set()
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender,stop_event=event)['claimed'],0)
        sender.assert_not_called()

    def test_stale_task_and_pending_extraction_block_but_timed_push_ignores_robot_hours(self):
        self.subscribe();task,notice=self.make_notice();sender=Mock()
        with self.connection() as conn:conn.execute('UPDATE future_tasks SET revision=revision+1')
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        with self.connection() as conn:conn.execute('UPDATE future_tasks SET revision=revision-1')
        with self.connection() as conn:conn.execute("INSERT INTO session_task_processing(session_id,user_id,session_date,enqueue_id) VALUES('source','u','2026-12-03',1)")
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        with self.connection() as conn:conn.execute('DELETE FROM session_task_processing')
        with self.connection() as conn:conn.execute("UPDATE proactive_settings SET body=body || '{\"enabled\":false}'::jsonb")
        sender.return_value=201
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['sent'],1)
        sender.assert_called_once()

    def test_second_fresh_check_rejects_change_after_committed_claim(self):
        self.subscribe();self.make_notice();sender=Mock()
        original=task_notices.current_notice
        calls=0
        def changed(*args,**kwargs):
            nonlocal calls
            calls+=1
            return original(*args,**kwargs) if calls==1 else None
        with patch.object(task_notices,'current_notice',side_effect=changed):
            stats=push.run_push_once(self.connection,now=NOW,send_fn=sender)
        self.assertEqual((stats['claimed'],stats['skipped']),(1,1));sender.assert_not_called()
        self.assertEqual(self.conn.execute('SELECT state FROM web_push_attempts').fetchone()['state'],'skipped')

    def test_robot_starting_after_claim_defers_push_until_interrupted_or_receipt_stale(self):
        self.subscribe();task,notice=self.make_notice();sender=Mock(return_value=201)
        original=task_notices.current_notice
        checks=0
        def playing_after_claim(conn,*args,**kwargs):
            nonlocal checks
            checks+=1
            if checks==2:
                conn.execute("""INSERT INTO reminder_deliveries(delivery_id,user_id,task_id,original_task_id,
                    task_version,device_id,title,status,notice_kind,occurred_at)
                    VALUES('d','u',%s,%s,%s,'robot','task','playing','reminder',%s)""",
                    (task['task_id'],task['task_id'],task_version(task),NOW))
            return original(conn,*args,**kwargs)
        with patch.object(task_notices,'current_notice',side_effect=playing_after_claim):
            self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['sent'],0)
        self.assertEqual(push.run_push_once(self.connection,now=NOW+timedelta(seconds=45),send_fn=sender)['claimed'],0)
        with self.connection() as conn:
            self.assertIsNotNone(original(conn,'u',notice,now=NOW+timedelta(seconds=91),for_send=True))
            conn.execute("UPDATE reminder_deliveries SET status='interrupted' WHERE delivery_id='d'")
        self.assertEqual(push.run_push_once(self.connection,now=NOW+timedelta(seconds=46),send_fn=sender)['sent'],1)
        sender.assert_called_once()

    def test_max_attempts_bounds_work_and_an_existing_claim_is_not_replayed(self):
        self.subscribe();self.subscribe(endpoint=ENDPOINT+'2');self.subscribe(endpoint=ENDPOINT+'3')
        self.make_notice();sender=Mock(return_value=201)
        stats=push.run_push_once(self.connection,now=NOW,send_fn=sender,max_attempts=2)
        self.assertEqual((stats['claimed'],sender.call_count),(2,2))
        self.conn.execute("UPDATE web_push_attempts SET state='claimed'");self.conn.commit()
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],1)

    def test_candidate_cursor_moves_past_stale_or_temporarily_blocked_notices(self):
        self.subscribe();self.subscribe('v',endpoint=ENDPOINT+'-v')
        task,old=self.make_notice(minutes=-2)
        task2,valid=self.make_notice(user='v',minutes=-1)
        with self.connection() as conn:conn.execute('UPDATE future_tasks SET revision=1 WHERE task_id=%s',(task['task_id'],))
        sender=Mock(return_value=201)
        first=push.run_push_once(self.connection,now=NOW,send_fn=sender,max_batch=1)
        self.assertEqual(first['claimed'],0);self.assertIsNotNone(first['next_cursor'])
        second=push.run_push_once(self.connection,now=NOW,send_fn=sender,max_batch=1,after_cursor=first['next_cursor'])
        self.assertEqual(second['sent'],1)
        self.assertEqual(sender.call_args.args[1]['notice_id'],valid)
        end=push.run_push_once(self.connection,now=NOW,send_fn=sender,max_batch=1,after_cursor=second['next_cursor'])
        self.assertIsNone(end['next_cursor'])

    def test_completed_and_expired_do_not_send_but_legacy_screen_receipts_do_not_replace_push(self):
        self.subscribe();task,notice=self.make_notice();sender=Mock()
        with self.connection() as conn:conn.execute("UPDATE future_tasks SET status='completed'")
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        with self.connection() as conn:conn.execute("UPDATE future_tasks SET status='pending'")
        self.assertEqual(push.run_push_once(self.connection,now=NOW+timedelta(minutes=20),send_fn=sender)['claimed'],0)
        with self.connection() as conn:
            conn.execute('UPDATE task_mobile_notices SET seen_at=%s,dismissed_at=%s',(NOW,NOW))
        sender.return_value=201
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['sent'],1)
        sender.assert_called_once()

    def test_predeadline_notice_is_shifted_to_due_time_and_edits_only_resend_when_rescheduled(self):
        self.subscribe();task,notice=self.make_notice()
        old_start=NOW-timedelta(minutes=30)
        with self.connection() as conn:
            conn.execute('UPDATE task_mobile_notices SET created_at=%s,available_at=%s,send_before_at=%s',
                         (old_start,old_start,NOW))
            self.assertIsNone(task_notices.current_notice(conn,'u',notice,now=NOW-timedelta(minutes=2),for_send=True))
        sender=Mock(return_value=201)
        self.assertEqual(push.run_push_once(self.connection,now=NOW-timedelta(minutes=2),send_fn=sender)['claimed'],0)
        with self.connection() as conn:
            self.assertEqual(task_notices.reconcile_user(conn,'u',now=NOW),[notice])
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['sent'],1)
        with self.connection() as conn:
            conn.execute("UPDATE future_tasks SET title='corrected title',revision=revision+1 WHERE task_id=%s",(task['task_id'],))
            self.assertEqual(len(task_notices.reconcile_user(conn,'u',now=NOW)),1)
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        later=NOW+timedelta(hours=1)
        with self.connection() as conn:
            conn.execute('UPDATE future_tasks SET due_time=%s,scheduled_at=%s,revision=revision+1 WHERE task_id=%s',
                         (later.time(),later,task['task_id']))
            self.assertEqual(len(task_notices.reconcile_user(conn,'u',now=later)),1)
        self.assertEqual(push.run_push_once(self.connection,now=later,send_fn=sender)['sent'],1)

    def test_previously_dispatched_old_notice_is_not_replayed_at_the_new_due_boundary(self):
        self.subscribe();task,notice=self.make_notice()
        with self.connection() as conn:
            conn.execute("UPDATE task_mobile_notices SET available_at=%s,send_before_at=%s",
                         (NOW-timedelta(minutes=30),NOW))
            conn.execute("""INSERT INTO web_push_attempts(notice_id,subscription_id,state,claimed_at)
                SELECT %s,subscription_id,'sent',%s FROM web_push_subscriptions""",
                (notice,NOW-timedelta(minutes=2)))
            self.assertEqual(task_notices.reconcile_user(conn,'u',now=NOW),[notice])
        sender=Mock()
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['claimed'],0)
        sender.assert_not_called()

    def test_provider_redirect_is_terminal_failure_and_never_retried(self):
        self.subscribe();self.make_notice();sender=Mock(return_value=307)
        self.assertEqual(push.run_push_once(self.connection,now=NOW,send_fn=sender)['failed'],1)
        push.run_push_once(self.connection,now=NOW,send_fn=sender)
        sender.assert_called_once()

    def test_shutdown_after_claim_skips_send_and_preserves_receipt(self):
        self.subscribe();self.make_notice();sender=Mock();event=threading.Event()
        original=task_notices.current_notice
        calls=0
        def stop(*args,**kwargs):
            nonlocal calls
            calls+=1
            if calls==2:event.set()
            return original(*args,**kwargs)
        with patch.object(task_notices,'current_notice',side_effect=stop):
            stats=push.run_push_once(self.connection,now=NOW,send_fn=sender,stop_event=event)
        self.assertEqual(stats['skipped'],1);sender.assert_not_called()


if __name__=='__main__':unittest.main()
