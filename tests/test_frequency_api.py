from contextlib import contextmanager
import os
import unittest

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from server.proactive_api import create_router


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'requires explicit TEMP table DB URL')
class FrequencyApiTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.db = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TEMP TABLE users (user_id text primary key)')
        self.db.execute("INSERT INTO users VALUES ('a'),('b')")
        self.db.execute('CREATE TEMP TABLE proactive_settings (user_id text primary key, body jsonb, version int)')
        self.db.execute('CREATE TEMP TABLE proactive_devices (user_id text primary key, applied_settings_version int)')
        @contextmanager
        def conn():
            with self.db.transaction():
                yield self.db
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != user_id+'-test':
                raise HTTPException(401)
        app = FastAPI()
        app.include_router(create_router(conn, auth))
        self.client = TestClient(app, headers={'X-API-Key':'a-test'})
        self.addCleanup(self.client.close)
        self.path = '/users/a/proactive-settings'

    def test_frequency_round_trip_preserves_schedule_and_legacy_writes_preserve_frequency(self):
        self.assertEqual(self.client.get(self.path).json()['proactive_frequency'], 'high')
        body = dict(enabled=True, timezone='Asia/Seoul', settings_version=0,
                    windows=[dict(day=1, start='08:15', end='09:30')], pause_until=None)
        self.assertEqual(self.client.put(self.path, json=body).status_code, 200)
        response = self.client.patch(self.path+'/frequency', json=dict(proactive_frequency='low', settings_version=1))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['windows'], body['windows'])
        self.assertEqual(response.json()['settings_version'], 2)
        response = self.client.put(self.path, json=dict(body, settings_version=2))
        self.assertEqual(response.json()['proactive_frequency'], 'low')
        self.assertEqual(self.client.patch(self.path+'/frequency',json=dict(proactive_frequency='high',settings_version=2)).status_code,409)
        response = self.client.put(self.path, json=dict(body, settings_version=3, proactive_frequency='medium'))
        self.assertEqual(response.json()['proactive_frequency'], 'medium')
        self.assertEqual(self.client.get(self.path).json()['proactive_frequency'], 'medium')

    def test_isolation_validation_and_reserved_marker_preserved(self):
        payload = dict(proactive_frequency='low', settings_version=0)
        self.assertEqual(self.client.patch('/users/b/proactive-settings/frequency',json=payload).status_code,401)
        self.assertEqual(self.client.patch(self.path+'/frequency',json=dict(payload, proactive_frequency='other')).status_code,422)
        self.assertEqual(self.client.patch(self.path+'/frequency',json=payload).status_code,200)
        self.db.execute("""UPDATE proactive_settings SET body=body || '{"exhibition_reset_id":"fixture"}'::jsonb WHERE user_id='a'""")
        response = self.client.put(self.path, json=dict(enabled=False,timezone='Asia/Seoul',settings_version=1))
        self.assertEqual(response.json()['exhibition_reset_id'], 'fixture')
        self.assertEqual(self.client.get('/users/b/proactive-settings',headers={'X-API-Key':'b-test'}).json()['proactive_frequency'],'high')
