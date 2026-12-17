"""Immediate schedules in PostgreSQL TEMP tables; no real data/model calls."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from server import task_processing as tasks


ROOT=Path(__file__).resolve().parents[1]
NOW=datetime(2026,12,1,0,tzinfo=timezone.utc)
QUOTE='12월 10일 오전 9시에 병원 예약이 있어'


def create(quote=QUOTE, **kwargs):
    return dict(action='create',source_turn_index=0,source_quote=quote,title='병원 예약',
                due_date='2026-12-10',due_time='09:00',time_precision='hour') | kwargs


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'),'explicit PostgreSQL TEMP-table check')
class TaskProcessingTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn=psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'],row_factory=dict_row,autocommit=True)
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE characters(character_id TEXT PRIMARY KEY)')
        self.conn.execute('''CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY,user_id TEXT,
            character_id TEXT,session_date DATE,transcript JSONB,raw_text TEXT)''')
        self.conn.execute((ROOT/'server/migrations/006_memory_pending.sql').read_text().replace(
            'CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        self.conn.execute('ALTER TABLE memory_pending_sessions ALTER COLUMN character_id DROP NOT NULL')
        self.conn.execute((ROOT/'server/migrations/001_future_tasks.sql').read_text().replace(
            'CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        self.conn.execute('ALTER TABLE future_tasks ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        self.conn.execute((ROOT/'server/migrations/009_immediate_tasks.sql').read_text().replace(
            'CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        self.conn.execute("INSERT INTO users VALUES('u'),('v')")
        self.conn.execute("INSERT INTO characters VALUES('study'),('cooking')")
        # A forbidden model call fails this test instead of consuming API credit.
        blocker=patch('server.memory.get_client',side_effect=AssertionError('No paid model calls'))
        blocker.start();self.addCleanup(blocker.stop)

    @contextmanager
    def connection(self):
        with self.conn.transaction():yield self.conn

    def source(self, sid, text=QUOTE, *, user='u', day=date(2026,12,1), enqueue=True, register=True):
        from psycopg.types.json import Jsonb
        turns=[{'role':'user','text':text},{'role':'assistant','text':'확인했어.'}]
        self.conn.execute('INSERT INTO raw_sessions VALUES(%s,%s,NULL,%s,%s,%s)',
                          (sid,user,day,Jsonb(turns),text))
        if enqueue:
            self.conn.execute('''INSERT INTO memory_pending_sessions(session_id,user_id,character_id,enqueued_at)
                VALUES(%s,%s,NULL,%s)''',(sid,user,NOW))
        if register:tasks.register_session(self.conn,user,sid)

    def process(self,sid,operations,user='u'):
        with self.connection() as conn:
            return tasks.process_session(conn,user,sid,extract_fn=lambda s,t:operations,now=NOW)

    def row(self, task_id=None):
        if task_id is None:return self.conn.execute('SELECT * FROM future_tasks ORDER BY task_id LIMIT 1').fetchone()
        return self.conn.execute('SELECT * FROM future_tasks WHERE task_id=%s',(task_id,)).fetchone()

    def make_task(self, sid='s1'):
        self.source(sid)
        self.process(sid,[create()])
        return self.row()

    def test_korean_title_preserves_multilingual_source_and_raw_transcript(self):
        quote = '明日午後３時半に佐藤さんと『君の名は。』を観る。'
        title = '佐藤와 『君の名は。』 관람'
        self.source('ja1', quote)
        self.process('ja1',[create(quote,title=title,due_date='2026-12-02',
                                  due_time='15:30',time_precision='minute')])
        row = self.row()
        self.assertEqual((row['title'],row['source_quote'],row['source_session_id']), (title,quote,'ja1'))
        raw = self.conn.execute("SELECT transcript, raw_text FROM raw_sessions WHERE session_id='ja1'").fetchone()
        self.assertEqual(raw['raw_text'], quote)
        self.assertEqual(raw['transcript'],[dict(role='user',text=quote),dict(role='assistant',text='확인했어.')])

    def test_registration_is_user_scoped_idempotent_and_never_promotes_raw_only(self):
        self.source('raw',enqueue=False)
        self.assertEqual(tasks.pending_count(self.conn,'u'),0)
        self.source('s1',register=False)
        self.assertFalse(tasks.register_session(self.conn,'v','s1'))
        self.assertTrue(tasks.register_session(self.conn,'u','s1'))
        self.assertFalse(tasks.register_session(self.conn,'u','s1'))
        self.assertEqual(tasks.pending_count(self.conn,'u'),1)
        self.assertEqual(tasks.pending_count(self.conn,'v'),0)
        self.assertEqual(tasks.managed_sessions(self.conn,'u',['raw','s1']),{'s1'})
        with self.assertRaises(tasks.TaskProcessingConflict):tasks.assert_sessions_ready(self.conn,'u',['s1'])

    def test_migration_backfills_only_current_unprocessed_queue(self):
        self.source('active',register=False)
        self.source('finished',register=False)
        self.source('raw',enqueue=False)
        self.conn.execute("UPDATE memory_pending_sessions SET completed_at=NOW() WHERE session_id='finished'")
        migration=(ROOT/'server/migrations/009_immediate_tasks.sql').read_text().replace(
            'CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS')
        self.conn.execute(migration);self.conn.execute(migration)
        self.assertEqual(tasks.managed_sessions(self.conn,'u',['active','finished','raw']),{'active'})

    def test_first_session_saves_task_but_leaves_raw_and_p5_counter(self):
        self.source('s1')
        result=self.process('s1',[create()])
        self.assertEqual(result['result']['created'],1)
        row=self.row()
        self.assertEqual(row['due_date'],date(2026,12,10))
        self.assertEqual(row['due_time'].strftime('%H:%M'),'09:00')
        self.assertEqual(row['status'],'pending')
        self.assertEqual(tasks.pending_count(self.conn,'u'),0)
        self.assertEqual(tasks.assert_sessions_ready(self.conn,'u',['s1']),{'s1'})
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM raw_sessions').fetchone()['n'],1)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM memory_pending_sessions WHERE completed_at IS NULL').fetchone()['n'],1)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM task_processing_events').fetchone()['n'],1)

    def test_same_session_time_correction_preserves_both_user_sources(self):
        from psycopg.types.json import Jsonb
        self.source('s1')
        final_quote='아니 병원 예약은 오전 10시로 할게'
        turns=[{'role':'user','text':QUOTE}, {'role':'assistant','text':'9시로 확인했어.'},
               {'role':'user','text':final_quote}]
        self.conn.execute('UPDATE raw_sessions SET transcript=%s WHERE session_id=%s',(Jsonb(turns),'s1'))
        evidence=[{'source_turn_index':0,'source_quote':QUOTE}]
        operation=create(quote=final_quote,source_turn_index=2,due_time='10:00',supporting_evidence=evidence)
        result=self.process('s1',[operation])
        self.assertEqual(result['result']['created'],1)
        row=self.row()
        self.assertEqual(row['due_date'],date(2026,12,10))
        self.assertEqual(row['due_time'].strftime('%H:%M'),'10:00')
        self.assertEqual(row['source_turn_index'],2)
        self.assertEqual(row['source_quote'],final_quote)
        event=self.conn.execute('SELECT * FROM task_processing_events').fetchone()
        self.assertEqual(event['source_quote'],final_quote)
        self.assertEqual(event['task_snapshot']['provenance']['supporting_evidence'],evidence)
        self.assertEqual(event['task_snapshot']['source_key'],row['source_key'])

    def test_no_schedule_and_successful_retry_do_not_call_model_twice(self):
        self.source('s1','배가 고파. 오늘 대화는 여기까지.')
        self.process('s1',[])
        with self.connection() as conn:
            result=tasks.process_session(conn,'u','s1',extract_fn=Mock(side_effect=AssertionError('repeat')),now=NOW)
        self.assertFalse(result['processed'])
        self.assertIsNone(self.row())
        self.assertEqual(tasks.status(self.conn,'u','s1')['session']['status'],'done')
        self.assertEqual(tasks.status(self.conn,'v','s1')['session']['status'],'not_registered')

    def test_edit_then_cancel_without_repeating_date_updates_same_row(self):
        original=self.make_task()
        quote='병원 예약 시간을 오전 10시로 바꿨어'
        self.source('s2',quote)
        update=create(quote,action='update',target_task_id=original['task_id'],expected_revision=0,due_time='10:00')
        self.process('s2',[update])
        self.assertEqual(self.row()['revision'],1)
        self.assertEqual(self.row()['due_time'].strftime('%H:%M'),'10:00')
        quote='그 병원 예약 취소됐어'
        self.source('s3',quote)
        self.process('s3',[dict(action='cancel',source_turn_index=0,source_quote=quote,
                               target_task_id=original['task_id'],expected_revision=1)])
        self.assertEqual(self.row()['status'],'cancelled')
        self.assertEqual(self.row()['revision'],2)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM future_tasks').fetchone()['n'],1)

    def test_complete_without_date_is_terminal_and_invalidates_revision(self):
        original=self.make_task()
        quote='그 병원 진료는 끝났어'
        self.source('s2',quote)
        self.process('s2',[dict(action='complete',source_turn_index=0,source_quote=quote,
                               target_task_id=original['task_id'],expected_revision=0)])
        self.assertEqual(self.row()['status'],'completed')
        self.assertEqual(self.row()['revision'],1)

    def test_finished_or_deleted_occurrence_is_not_created_again(self):
        original=self.make_task()
        self.conn.execute("UPDATE future_tasks SET status='cancelled',revision=revision+1 WHERE task_id=%s",(original['task_id'],))
        self.source('s2')
        result=self.process('s2',[create()])
        self.assertEqual(result['result']['duplicates'],1)
        self.assertEqual(self.row()['status'],'cancelled')
        with self.connection() as conn:
            tasks.record_task_deleted(conn,'u',self.row())
            conn.execute('DELETE FROM future_tasks WHERE task_id=%s',(original['task_id'],))
        self.source('s3')
        result=self.process('s3',[create()])
        self.assertEqual(result['result']['duplicates'],1)
        self.assertIsNone(self.row())
        self.assertEqual(tasks.pending_count(self.conn,'u'),0)

    def test_source_user_and_full_batch_validation_before_writes(self):
        self.source('s1')
        with self.assertRaises(ValueError):self.process('s1',[create()],user='v')
        with self.assertRaises(ValueError):self.process('s1',[create(),create(source_quote='invented')])
        self.assertIsNone(self.row())
        self.assertEqual(tasks.pending_count(self.conn,'u'),1)

    def test_task_event_or_ledger_failure_rolls_back_schedule_changes(self):
        self.source('s1')
        self.conn.execute('ALTER TABLE task_processing_events ADD CHECK(false)')
        with self.assertRaises(Exception):self.process('s1',[create()])
        self.assertIsNone(self.row())
        self.assertEqual(tasks.pending_count(self.conn,'u'),1)

    def test_independent_commits_keep_first_schedule_when_next_session_fails(self):
        self.source('s1')
        self.source('s2','다음 일정도 있을까?')
        def extraction(session, known):
            if session['session_id']=='s1':return [create()]
            raise ValueError('synthetic failed task extraction')
        with self.assertRaises(ValueError):
            tasks.process_pending_tasks(self.connection,'u',extract_fn=extraction,now=NOW)
        self.assertIsNotNone(self.row())
        self.assertEqual(tasks.status(self.conn,'u','s1')['session']['status'],'done')
        self.assertEqual(tasks.status(self.conn,'u','s2')['session']['status'],'pending')
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM memory_pending_sessions WHERE completed_at IS NULL').fetchone()['n'],2)

    def test_changed_snapshot_detected_before_any_create(self):
        self.source('s1')
        altered=[dict(task_id=999,revision=1,status='pending',title='concurrent',due_date=date(2026,12,10),due_time=None)]
        with patch.object(tasks,'_task_context',side_effect=[[],altered]):
            with self.assertRaises(tasks.TaskProcessingConflict):self.process('s1',[create()])
        self.assertIsNone(self.row())
        self.assertEqual(tasks.pending_count(self.conn,'u'),1)

    def test_manual_edit_after_raw_upload_wins_over_delayed_utterance(self):
        original=self.make_task()
        quote='그 병원 예약 취소됐어'
        self.source('s2',quote)
        self.conn.execute('''UPDATE future_tasks SET revision=revision+1,title='직접 바꾼 예약',updated_at=%s
            WHERE task_id=%s''',(datetime(2026,12,1,1,tzinfo=timezone.utc),original['task_id']))
        result=self.process('s2',[dict(action='cancel',source_turn_index=0,source_quote=quote,
                                      target_task_id=original['task_id'],expected_revision=1)])
        self.assertEqual(result['result']['stale'],1)
        self.assertEqual(self.row()['status'],'pending')
        self.assertEqual(self.row()['title'],'직접 바꾼 예약')
        self.assertEqual(self.row()['revision'],1)

    def test_late_old_session_cannot_undo_newer_schedule_change(self):
        original=self.make_task()
        quote='병원 예약 시간을 오전 10시로 바꿨어'
        self.source('newer',quote,day=date(2026,12,3))
        self.process('newer',[create(quote,action='update',target_task_id=original['task_id'],expected_revision=0,due_time='10:00')])
        older='그 병원 예약 취소됐어'
        self.source('older',older,day=date(2026,12,2))
        result=self.process('older',[dict(action='cancel',source_turn_index=0,source_quote=older,
                                         target_task_id=original['task_id'],expected_revision=1)])
        self.assertEqual(result['result']['stale'],1)
        self.assertEqual(self.row()['status'],'pending')
        self.assertEqual(self.row()['due_time'].strftime('%H:%M'),'10:00')

    def test_old_slot_cannot_be_recreated_after_task_is_rescheduled(self):
        original=self.make_task()
        quote='병원 예약을 12월 11일 오전 9시로 미뤘어'
        self.source('newer',quote,day=date(2026,12,3))
        self.process('newer',[create(quote,action='update',target_task_id=original['task_id'],
                                     expected_revision=0,due_date='2026-12-11')])
        self.source('late-old',day=date(2026,12,2))
        result=self.process('late-old',[create()])
        self.assertEqual(result['result']['duplicates'],1)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM future_tasks').fetchone()['n'],1)
        self.assertEqual(self.row()['due_date'],date(2026,12,11))
        self.assertEqual(self.row()['revision'],1)

    def test_read_status_and_context_limit_never_invoke_inference(self):
        self.source('s1')
        self.assertEqual(tasks.status(self.conn,'u')['pending_count'],1)
        self.make_task('s2')
        with patch.object(tasks,'MAX_TASK_CONTEXT',0):
            with self.assertRaises(ValueError):self.process('s1',[])
        self.assertEqual(tasks.status(self.conn,'u')['pending_count'],1)

    def test_busy_writer_has_no_task_or_receipt_side_effects(self):
        self.source('s1')
        with patch('server.memory_pending.lock_user',return_value=False):
            result=tasks.process_pending_tasks(self.connection,'u',extract_fn=Mock(side_effect=AssertionError()),now=NOW)
        self.assertEqual(result['status'],'busy')
        self.assertEqual(result['remaining'],1)
        self.assertIsNone(self.row())

    def test_maximum_pending_pass_bound_and_aggregate_counts(self):
        for n in range(6):self.source(f's{n}','일정 없는 대화')
        result=tasks.process_pending_tasks(self.connection,'u',extract_fn=lambda s,t:[],now=NOW)
        self.assertEqual(result['status'],'remaining')
        self.assertEqual(len(result['processed']),5)
        self.assertEqual(result['remaining'],1)
        second=tasks.process_pending_tasks(self.connection,'u',extract_fn=lambda s,t:[],now=NOW)
        self.assertEqual(second['status'],'done')
        self.assertEqual(second['counts']['created'],0)
        self.assertEqual(len(second['processed']),1)


if __name__=='__main__':unittest.main()
