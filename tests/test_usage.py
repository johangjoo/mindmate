import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from server.usage_api import UsageUpdate, create_router, serialize

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from usage_recorder import UsageRecorder


def payload(**changes):
    return dict(character_id='study', started_at=(datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat(),
                duration_seconds=60, status='active', end_reason=None, **changes)


class UsageValidationTests(unittest.TestCase):
    def test_requires_offset_finite_nonnegative_and_end_reason(self):
        for values in [dict(duration_seconds=-1), dict(duration_seconds=float('inf')),
                       dict(started_at='2026-01-01T00:00:00'), dict(status='completed'),
                       dict(end_reason='sleep'), dict(user_id='other'),
                       dict(status='completed',end_reason='error'),
                       dict(started_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())]:
            value = payload(); value.update(values)
            with self.assertRaises(ValidationError): UsageUpdate(**value)

    def test_stale_active_duration_never_counts_offline_time(self):
        at = datetime.now(timezone.utc)
        row = dict(started_at=at-timedelta(minutes=5), last_seen_at=at-timedelta(seconds=91),
                   duration_seconds=120, status='active', end_reason=None, ended_at=None)
        result = serialize(row, at)
        self.assertEqual(result['status'], 'interrupted')
        self.assertEqual(result['duration_seconds'], 120)
        self.assertEqual(result['ended_at'], row['started_at']+timedelta(seconds=120))
        self.assertTrue(result['confirmed_only'])
        self.assertEqual(row['status'], 'active')  # GET does not mutate DB.
        row['last_seen_at'] = at  # Delayed/replayed checkpoint is still not a live session.
        self.assertEqual(serialize(row, at)['status'], 'interrupted')


class UsageRecorderTests(unittest.IsolatedAsyncioTestCase):
    async def test_final_time_excludes_upload_and_retries_same_id(self):
        memory = SimpleNamespace(base_url='https://example.invalid', user_id='test', api_key='secret')
        with tempfile.TemporaryDirectory() as directory:
            received = []
            def offline(*args): raise OSError('offline')
            recorder = UsageRecorder(memory, 'study', directory=directory, send=offline)
            with patch('usage_recorder.time.monotonic', return_value=100): recorder.start()
            with patch('usage_recorder.time.monotonic', return_value=165): recorder.finish('sleep')
            await recorder.close()
            data = json.loads(recorder.path.read_text())
            self.assertEqual(data['duration_seconds'], 65)
            self.assertEqual(data['status'], 'completed')
            self.assertNotIn('secret', recorder.path.read_text())
            next_recorder = UsageRecorder(memory, 'study', directory=directory, send=lambda i,p: received.append((i,p)))
            next_recorder.start()
            for _ in range(100):
                if any(i == recorder.usage_id for i,p in received): break
                await asyncio.sleep(.01)
            next_recorder.finish('cancelled'); await next_recorder.close()
            self.assertEqual([i for i,p in received].count(recorder.usage_id), 1)
            self.assertFalse(recorder.path.exists())
            self.assertEqual(received[-1][1]['status'], 'interrupted')

    async def test_interrupted_checkpoint_and_account_outboxes_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = SimpleNamespace(base_url='https://example.invalid', user_id='a', api_key='secret')
            received = []
            recorder = UsageRecorder(memory, 'study', directory=directory, send=lambda i,p: received.append((i,p)))
            old = recorder.directory / (str(uuid4())+'.json')
            recorder._save(old, payload())
            os.utime(old, (1,1))
            memory_b = SimpleNamespace(base_url=memory.base_url, user_id='b', api_key='other')
            other = UsageRecorder(memory_b,'study',directory=directory,send=lambda i,p:None)
            self.assertNotEqual(other.directory, recorder.directory)
            recorder.start()
            for _ in range(100):
                if not old.exists(): break
                await asyncio.sleep(.01)
            recorder.finish('error'); await recorder.close()
            recovered = next(p for i,p in received if i == old.stem)
            self.assertEqual(recovered['end_reason'],'connection_lost')
            self.assertEqual(recovered['duration_seconds'],60)


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table database check')
class UsageDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        sql = (ROOT/'server/migrations/004_conversation_usage.sql').read_text()
        sql = sql.replace('CREATE TABLE IF NOT EXISTS', 'CREATE TEMP TABLE IF NOT EXISTS')
        self.conn.execute(sql); self.conn.execute(sql)
        self.conn.execute("INSERT INTO users VALUES ('a'), ('b')")
        @contextmanager
        def conn():
            with self.conn.transaction(): yield self.conn
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != user_id+'-test': raise HTTPException(401, 'invalid')
        app = FastAPI(); app.include_router(create_router(conn,auth))
        self.client = TestClient(app, headers={'X-API-Key':'a-test'})
        self.addCleanup(self.client.close)
        self.value = payload()
        self.id = str(uuid4())
        self.path = '/users/a/usage-sessions'

    def put(self, **updates):
        return self.client.put(self.path+'/'+self.id, json=dict(self.value, **updates))

    def test_idempotent_terminal_rejects_late_heartbeat_and_other_user(self):
        self.assertEqual(self.put().status_code,200)
        self.assertEqual(self.put().status_code,200)
        self.assertEqual(self.put(duration_seconds=45).json()['duration_seconds'],60)
        self.assertEqual(self.put(duration_seconds=100,status='completed',end_reason='sleep').status_code,200)
        self.assertEqual(self.put(duration_seconds=110).json()['status'],'completed')
        self.assertEqual(self.put(character_id='cooking').status_code,409)
        rows = self.client.get(self.path).json()['items']
        self.assertEqual(len(rows),1); self.assertEqual(rows[0]['duration_seconds'],100)
        self.assertEqual(self.client.get('/users/b/usage-sessions').status_code,401)
        self.assertEqual(self.client.get('/users/b/usage-sessions',headers={'X-API-Key':'b-test'}).json()['items'],[])
        self.assertEqual(self.client.get('/users/b/usage-sessions?before='+self.id,headers={'X-API-Key':'b-test'}).status_code,404)

    def test_latest_first_pagination_and_finish_without_start(self):
        ids=[]
        for seconds in (300,200,100):
            self.id=str(uuid4()); ids.append(self.id)
            self.value['started_at']=(datetime.now(timezone.utc)-timedelta(seconds=seconds)).isoformat()
            self.assertEqual(self.put(status='completed',end_reason='sleep').status_code,200)
        page=self.client.get(self.path+'?limit=2').json()
        self.assertEqual([r['usage_id'] for r in page['items']],list(reversed(ids))[:2])
        last=self.client.get(self.path+'?limit=2&before='+page['next_cursor']).json()
        self.assertEqual([r['usage_id'] for r in last['items']],[ids[0]])
        self.assertIsNone(last['next_cursor'])
        self.assertEqual(self.client.get(self.path+'?limit=0').status_code,422)


if __name__=='__main__': unittest.main()
