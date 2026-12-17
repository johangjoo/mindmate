"""P5 HTTP flow over isolated PostgreSQL TEMP tables; never calls a paid API."""
from contextlib import contextmanager
from datetime import date
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import Header, HTTPException
from fastapi.testclient import TestClient


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table PostgreSQL check')
class PendingApiTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from server import main as api
        self.api = api
        self.conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row, autocommit=True)
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE characters(character_id TEXT PRIMARY KEY)')
        self.conn.execute('''CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY,user_id TEXT,
            character_id TEXT,session_date DATE,transcript JSONB,raw_text TEXT)''')
        sql = (Path(__file__).resolve().parents[1]/'server/migrations/006_memory_pending.sql').read_text()
        self.conn.execute(sql.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        self.conn.execute('ALTER TABLE memory_pending_sessions ALTER COLUMN character_id DROP NOT NULL')
        migrations = Path(__file__).resolve().parents[1]/'server/migrations'
        for name in ('001_future_tasks.sql','009_immediate_tasks.sql'):
            sql = (migrations/name).read_text(encoding='utf-8')
            self.conn.execute(sql.replace('CREATE TABLE IF NOT EXISTS','CREATE TEMP TABLE IF NOT EXISTS'))
        self.conn.execute('ALTER TABLE future_tasks ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        # Every new schedule table is shadowed in pg_temp before any API call.
        # Never allow a missing fixture table to fall through to public data.
        for table in ('users','characters','raw_sessions','memory_pending_sessions','future_tasks',
                      'session_task_processing','task_processing_events'):
            row=self.conn.execute('SELECT relnamespace=pg_my_temp_schema() AS temporary FROM pg_class WHERE oid=%s::regclass',
                                  (table,)).fetchone()
            self.assertTrue(row['temporary'],table)
        self.conn.execute("INSERT INTO users VALUES('u'),('v')")
        self.conn.execute("INSERT INTO characters VALUES('study'),('cooking')")
        @contextmanager
        def connection():
            with self.conn.transaction():
                yield self.conn
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != user_id+'-fixture':
                raise HTTPException(401, 'Invalid key')
        self.old_overrides = dict(api.app.dependency_overrides)
        api.app.dependency_overrides[api.require_api_key] = auth
        self.addCleanup(lambda: (api.app.dependency_overrides.clear(),
                                api.app.dependency_overrides.update(self.old_overrides)))
        for name, value in [('get_conn',connection),('require_user_profile',lambda u: {}),
                            ('active_documents', lambda conn, user_id: None)]:
            patcher = patch.object(api, name, value)
            patcher.start(); self.addCleanup(patcher.stop)
        self.task_extractor=Mock(return_value=[])
        task_patch=patch('server.task_extractor.extract_task_changes',self.task_extractor)
        task_patch.start();self.addCleanup(task_patch.stop)
        self.client = TestClient(api.app, headers={'X-API-Key':'u-fixture'}, raise_server_exceptions=False)
        self.addCleanup(self.client.close)
        self.path = '/users/u/characters/study/memory-pending/flush'

    def payload(self, **changes):
        return dict(client_session_id=str(uuid4()),character_id='study',session_date='2026-12-01',
                    enqueue_memory=True,turns=[dict(role='user',text='합성 시험 발언')]) | changes

    def post(self, payload):
        return self.client.post('/users/u/sessions',json=payload)

    def count(self, table):
        return self.conn.execute('SELECT count(*) AS n FROM '+table).fetchone()['n']

    def test_progress_reads_account_queue_without_processing(self):
        path = '/users/u/memory-pending/status'
        self.assertEqual(self.client.get(path).json(), {'pending_count': 0, 'batch_size': 5})
        for index in range(6):
            self.assertEqual(self.post(self.payload(character_id='study' if index % 2 else 'cooking')).status_code, 200)
        with patch.object(self.api.memory_pending, 'flush_pending', side_effect=AssertionError('read cannot flush')):
            for _ in range(2):
                response = self.client.get(path)
                self.assertEqual(response.json(), {'pending_count': 6, 'batch_size': 5})
                self.assertIn('no-store', response.headers['cache-control'])
            self.assertEqual(self.client.get('/users/v/memory-pending/status').status_code, 401)
            self.assertEqual(self.client.get('/users/v/memory-pending/status', headers={'X-API-Key': 'v-fixture'}).json(),
                             {'pending_count': 0, 'batch_size': 5})
        self.assertEqual(self.count('memory_pending_sessions'), 6)

    def test_raw_and_queue_atomic_replay_and_conflicts(self):
        payload = self.payload()
        for _ in range(2):
            response = self.post(payload)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['session_id'],payload['client_session_id'])
            self.assertEqual(response.json()['memory_queue'],{'enqueued':True})
        self.assertEqual(self.count('raw_sessions'),1)
        self.assertEqual(self.count('memory_pending_sessions'),1)
        self.assertEqual(self.count('session_task_processing'),1)
        self.task_extractor.assert_not_called()
        self.assertEqual(self.post(payload | dict(turns=[dict(role='user',text='다른 발언')])).status_code,409)
        self.assertEqual(self.post(payload | dict(enqueue_memory=False)).status_code,409)
        self.assertEqual(self.client.post('/users/v/sessions',json=payload).status_code,401)
        self.assertEqual(self.client.post('/users/v/sessions',json=payload,
                                         headers={'X-API-Key':'v-fixture'}).status_code,409)

    def test_raw_only_is_not_promoted_and_invalid_enqueue_writes_nothing(self):
        payload = self.payload(enqueue_memory=False)
        self.assertEqual(self.post(payload).status_code,200)
        self.assertEqual(self.post(payload | dict(enqueue_memory=True)).status_code,409)
        self.assertEqual(self.count('memory_pending_sessions'),0)
        self.assertEqual(self.count('session_task_processing'),0)
        self.assertEqual(self.client.post(self.path,json={}).status_code,200)
        self.task_extractor.assert_not_called()
        self.assertEqual(self.post(self.payload(character_id='unknown')).status_code,422)
        self.assertEqual(self.post(self.payload(turns=[dict(role='assistant',text='제안')])).status_code,422)
        self.assertEqual(self.count('raw_sessions'),1)

    def test_queue_insert_failure_rolls_back_raw_and_strict_force(self):
        self.conn.execute('ALTER TABLE memory_pending_sessions ADD CONSTRAINT synthetic_failure CHECK(false)')
        self.assertEqual(self.post(self.payload()).status_code,500)
        self.assertEqual(self.count('raw_sessions'),0)
        self.assertEqual(self.client.post(self.path,json={'force':'false'}).status_code,422)
        self.assertEqual(self.client.post(self.path,json={'other':True}).status_code,422)
        self.assertEqual(self.client.post('/users/v/characters/study/memory-pending/flush',json={}).status_code,401)

    def test_five_then_six_prompt_and_manual_consumption(self):
        from server import memory, memory_batch, future_tasks, character_memory
        def extract(rows, active_character_id):
            return [dict(source_session_id=s['session_id'],session_date=s['session_date'],
                         facts=[],future_tasks=[]) for s in rows]
        pack = dict(text='저장 기억',user={},character={},counts={},included_memory_ids=[],blocked_memory_ids=[])
        with patch.object(memory_batch,'extract_batch_memories',side_effect=extract) as extraction, \
             patch.object(memory,'store_facts',return_value=[]), \
             patch.object(future_tasks,'store_future_tasks',return_value=dict(tasks=[],skipped=0)), \
             patch.object(character_memory,'refresh_memory_sections_after_fact_update',return_value=[]), \
             patch.object(self.api,'get_or_build_character_memory_pack',return_value=pack):
            for n in range(1,6):
                self.assertEqual(self.post(self.payload(character_id=('study', 'cooking', None)[n % 3])).status_code,200)
                response = self.client.post(self.path,json={})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['status'],'saved' if n==5 else 'waiting')
                response = self.client.get('/users/u/memory-pack')
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['pending_memory']['session_count'],0 if n==5 else n)
            extraction.assert_called_once()
            for route in ('/users/u/memory-pending/flush',
                          '/users/u/characters/cooking/memory-pending/flush'):
                empty = self.client.post(route, json={})
                self.assertEqual(empty.status_code, 200, empty.text)
                self.assertEqual(empty.json()['pending_count'], 0)
            self.assertEqual(self.count('raw_sessions'),5)
            sixth = self.payload()
            self.assertEqual(self.post(sixth).status_code,200)
            response = self.client.get('/users/u/characters/study/memory-pack').json()
            self.assertEqual(response['pending_memory']['session_ids'],[sixth['client_session_id']])
            for route in ('/users/u/memory-pack', '/users/u/characters/cooking/memory-pack'):
                common = self.client.get(route)
                self.assertEqual(common.status_code, 200, common.text)
                self.assertEqual(common.json()['pending_memory'], response['pending_memory'])
            self.assertEqual(self.client.get('/users/v/memory-pack').status_code, 401)
            self.assertEqual(self.client.post('/users/v/memory-pending/flush', json={}).status_code, 401)
            # Manual immediate extraction consumes its own pending reference in the same transaction.
            with patch.object(self.api,'extract_session_memories',return_value=([],[])), \
                 patch.object(self.api,'store_facts',return_value=[]), \
                 patch.object(self.api,'store_future_tasks',return_value=dict(tasks=[],skipped=0)), \
                 patch.object(self.api,'refresh_memory_sections_after_fact_update',return_value=[]):
                response = self.client.post('/users/u/sessions/'+sixth['client_session_id']+'/extract',json={})
                self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(self.count('raw_sessions'),6)
            self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM memory_pending_sessions WHERE completed_at IS NULL').fetchone()['n'],0)

    def test_failed_batch_preserves_queue_and_snapshot_errors_are_explicit(self):
        from server import memory_batch
        from psycopg.errors import SerializationFailure
        self.post(self.payload())
        with patch.object(memory_batch,'extract_batch_memories',side_effect=ValueError('synthetic')):
            response=self.client.post(self.path,json={'force':True})
            self.assertEqual(response.status_code,502,response.text)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM memory_pending_sessions WHERE completed_at IS NULL').fetchone()['n'],1)
        with patch.object(self.api,'get_or_build_character_memory_pack',side_effect=SerializationFailure('synthetic')):
            response=self.client.get('/users/u/characters/study/memory-pack')
            self.assertEqual(response.status_code,503)
            self.assertEqual(response.json()['detail']['code'],'memory_snapshot_retry')

    def test_schedule_ledger_insert_failure_rolls_back_raw_and_p5_reference(self):
        self.conn.execute('ALTER TABLE session_task_processing ADD CONSTRAINT synthetic_task_failure CHECK(false)')
        self.assertEqual(self.post(self.payload()).status_code,500)
        for table in ('raw_sessions','memory_pending_sessions','session_task_processing','future_tasks','task_processing_events'):
            self.assertEqual(self.count(table),0,table)
        self.task_extractor.assert_not_called()

    def schedule_payload(self, text='2099년 1월 2일 오전 9시에 병원 예약이 있어'):
        return self.payload(session_date='2099-01-01',turns=[dict(role='user',text=text)])

    def creation(self, text='2099년 1월 2일 오전 9시에 병원 예약이 있어'):
        return dict(action='create',title='병원 예약',due_date='2099-01-02',due_time='09:00',
                    time_precision='hour',source_turn_index=0,source_quote=text)

    def task_rows(self):
        return self.conn.execute('SELECT * FROM future_tasks ORDER BY task_id').fetchall()

    def outstanding(self):
        return self.conn.execute('SELECT count(*) AS n FROM memory_pending_sessions WHERE completed_at IS NULL').fetchone()['n']

    def test_first_schedule_is_immediate_second_cancellation_survives_p5_and_manual_extract(self):
        from server import memory, memory_batch, future_tasks, character_memory
        first=self.schedule_payload()
        self.assertEqual(self.post(first).status_code,200)
        self.task_extractor.return_value=[self.creation()]
        response=self.client.post(self.path,json={})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'waiting')
        self.assertEqual(response.json()['pending_count'],1)
        self.assertEqual(response.json()['task_processing']['counts']['created'],1)
        row=self.task_rows()[0]
        self.assertEqual(str(row['due_date']),'2099-01-02')
        self.assertEqual(row['due_time'].strftime('%H:%M'),'09:00')
        self.assertEqual(row['status'],'pending')
        self.assertEqual(self.outstanding(),1)
        second=self.schedule_payload('그 병원 예약 취소됐어')
        self.assertEqual(self.post(second).status_code,200)
        self.task_extractor.return_value=[dict(action='cancel',target_task_id=row['task_id'],expected_revision=0,
            source_turn_index=0,source_quote=second['turns'][0]['text'])]
        response=self.client.post(self.path,json={})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['pending_count'],2)
        self.assertEqual(response.json()['task_processing']['counts']['cancelled'],1)
        self.assertEqual(self.task_rows()[0]['status'],'cancelled')
        self.task_extractor.return_value=[]
        for _ in range(3):
            self.assertEqual(self.post(self.schedule_payload('일반 합성 대화')).status_code,200)
        obsolete={key:value for key,value in self.creation().items() if key!='action'}
        def old_batch(rows,active_character_id):
            self.assertTrue(all(row['schedules_already_processed'] for row in rows))
            return [dict(source_session_id=row['session_id'],session_date=row['session_date'],facts=[],
                         future_tasks=[obsolete] if row['session_id']==first['client_session_id'] else []) for row in rows]
        with patch.object(memory_batch,'extract_batch_memories',side_effect=old_batch), \
             patch.object(memory,'store_facts',return_value=[]), \
             patch.object(future_tasks,'store_future_tasks',side_effect=AssertionError('P5 must not replay task writes')), \
             patch.object(character_memory,'refresh_memory_sections_after_fact_update',return_value=[]):
            response=self.client.post(self.path,json={})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'saved')
        self.assertEqual(response.json()['future_tasks_saved'],0)
        self.assertEqual(response.json()['future_tasks_skipped'],1)
        self.assertEqual(self.outstanding(),0)
        self.assertEqual(len(self.task_rows()),1)
        self.assertEqual(self.task_rows()[0]['status'],'cancelled')
        self.assertEqual(self.task_extractor.call_count,5)
        with patch.object(self.api,'extract_session_memories',return_value=([],[obsolete])), \
             patch.object(self.api,'store_facts',return_value=[]), \
             patch.object(self.api,'store_future_tasks',side_effect=AssertionError('Manual extraction must not replay schedules')), \
             patch.object(self.api,'refresh_memory_sections_after_fact_update',return_value=[]):
            response=self.client.post('/users/u/sessions/'+first['client_session_id']+'/extract',json={})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['future_tasks_skipped'],1)
        self.assertEqual(self.task_rows()[0]['status'],'cancelled')
        self.assertEqual(self.task_extractor.call_count,5)

    def test_schedule_commit_survives_later_memory_failure(self):
        from server import memory_batch
        first=self.schedule_payload()
        self.assertEqual(self.post(first).status_code,200)
        for _ in range(4):
            self.assertEqual(self.post(self.schedule_payload('일반 합성 대화')).status_code,200)
        self.task_extractor.side_effect=lambda s,existing: [self.creation()] if s['session_id']==first['client_session_id'] else []
        with patch.object(memory_batch,'extract_batch_memories',side_effect=ValueError('synthetic fact pipeline failure')):
            response=self.client.post(self.path,json={})
        self.assertEqual(response.status_code,502,response.text)
        self.assertEqual(response.json()['detail']['task_processing']['counts']['created'],1)
        self.assertEqual(self.outstanding(),5)
        self.assertEqual(len(self.task_rows()),1)
        self.assertEqual(self.task_rows()[0]['status'],'pending')
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM session_task_processing WHERE completed_at IS NOT NULL').fetchone()['n'],5)
        self.assertEqual(self.task_extractor.call_count,5)
        with patch.object(memory_batch,'extract_batch_memories',side_effect=ValueError('synthetic repeated fact failure')):
            self.assertEqual(self.client.post(self.path,json={}).status_code,502)
        self.assertEqual(self.task_extractor.call_count,5)
        self.assertEqual(len(self.task_rows()),1)

    def test_schedule_failure_preserves_its_receipt_and_blocks_memory_consumption(self):
        from server import memory_batch
        first=self.schedule_payload()
        self.assertEqual(self.post(first).status_code,200)
        self.task_extractor.side_effect=ValueError('synthetic invalid schedule output')
        with patch.object(memory_batch,'extract_batch_memories',side_effect=AssertionError('facts cannot overtake failed schedules')):
            response=self.client.post(self.path,json={'force':True})
        self.assertEqual(response.status_code,502,response.text)
        self.assertEqual(self.outstanding(),1)
        self.assertEqual(self.count('future_tasks'),0)
        self.assertIsNone(self.conn.execute('SELECT completed_at FROM session_task_processing').fetchone()['completed_at'])

    def test_schedule_status_is_authenticated_read_only_and_account_scoped(self):
        first=self.schedule_payload()
        self.assertEqual(self.post(first).status_code,200)
        path='/users/u/task-processing/status'
        with patch.object(self.api.task_processing,'process_pending_tasks',side_effect=AssertionError('status cannot process')):
            response=self.client.get(path,params={'session_id':first['client_session_id']})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['pending_count'],1)
            self.assertEqual(response.json()['session']['status'],'pending')
            self.assertIn('no-store',response.headers['cache-control'])
            self.assertEqual(self.client.get('/users/v/task-processing/status').status_code,401)
            response=self.client.get('/users/v/task-processing/status',params={'session_id':first['client_session_id']},
                                     headers={'X-API-Key':'v-fixture'})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['pending_count'],0)
            self.assertEqual(response.json()['session']['status'],'not_registered')
            self.assertIsNone(response.json()['session']['result'])
        self.task_extractor.assert_not_called()
        self.assertEqual(self.outstanding(),1)


if __name__ == '__main__':
    unittest.main()
