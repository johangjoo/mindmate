"""Account-scoped language HTTP checks. No network or production credentials required."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from threading import Lock
import unittest

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server.response_language import MAX_BODY_BYTES, MAX_VERSION, create_router


PATH = '/users/u/response-language'
DDL = (Path(__file__).resolve().parents[1] / 'server/migrations/011_response_language.sql').read_text('utf8')


def auth(user_id: str, x_api_key: str = Header(default='')):
    if x_api_key != user_id + '-fixture':
        raise HTTPException(401, 'Invalid key')


def make_client(connection):
    app = FastAPI()
    app.include_router(create_router(connection, auth))
    return TestClient(app, headers={'X-API-Key': 'u-fixture'}, raise_server_exceptions=False)


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.addCleanup(self.conn.close)
        self.conn.row_factory = lambda cur, row: dict(zip([col[0] for col in cur.description], row))
        self.conn.executescript("""
            CREATE TABLE users (user_id TEXT PRIMARY KEY, persona TEXT, api_key TEXT,
                response_language TEXT NOT NULL DEFAULT 'ko',
                response_language_version INTEGER NOT NULL DEFAULT 0);
            INSERT INTO users (user_id,persona,api_key) VALUES ('u','old','secret'),('v','other','private');
        """)
        self.lock = Lock()
        self.calls = 0
        self.fail_write = False
        self.client = make_client(self.connection)
        self.addCleanup(self.client.close)

    @contextmanager
    def connection(self):
        with self.lock, self.conn:
            self.calls += 1
            yield self

    def execute(self, query, args):
        cursor = self.conn.execute(query.replace('%s', '?'), args)
        if self.fail_write and 'UPDATE users' in query:
            raise RuntimeError('simulated failed commit')
        return cursor

    def edit(self, language, version):
        return self.client.put(PATH, json=dict(response_language=language, expected_version=version))

    def test_all_values_and_independent_versions(self):
        old = self.conn.execute("SELECT * FROM users WHERE user_id='v'").fetchone()
        get = self.client.get(PATH)
        self.assertEqual(get.headers['cache-control'], 'private, no-store')
        self.assertEqual(get.json(), dict(response_language='ko', version=0))
        for version, lang in enumerate(('ja','ja','en','zh','auto','ko')):
            put = self.edit(lang, version)
            self.assertEqual(put.status_code, 200, put.text)
            self.assertEqual(put.headers['cache-control'], 'private, no-store')
            self.assertEqual(put.json(), dict(response_language=lang, version=version+1))
            self.assertEqual(put.json(), self.client.get(PATH).json())
        self.assertEqual(old, self.conn.execute("SELECT * FROM users WHERE user_id='v'").fetchone())
        self.assertEqual(dict(persona='old', api_key='secret'),
                         self.conn.execute("SELECT persona,api_key FROM users WHERE user_id='u'").fetchone())

    def test_stale_and_competing_changes(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda l: self.edit(l, 0), ('ja','en')))
        self.assertEqual(sorted(r.status_code for r in results), [200,409])
        self.assertEqual(self.client.get(PATH).json(), next(r.json() for r in results if r.is_success))
        self.assertEqual(self.edit('auto', 0).status_code, 409)
        self.assertEqual(self.client.get(PATH).json()['version'], 1)

    def test_write_failure_does_not_change_account(self):
        self.fail_write = True
        self.assertEqual(self.edit('ja', 0).status_code, 500)
        self.assertEqual(self.client.get(PATH).json(), dict(response_language='ko', version=0))

    def test_auth_before_read_and_write(self):
        for method in ('GET','PUT'):
            for path, key in [(PATH, ''), ('/users/v/response-language', 'u-fixture')]:
                r = self.client.request(method, path, content=b'bad', headers={'X-API-Key': key})
                self.assertEqual(r.status_code, 401)
        self.assertEqual(self.calls, 0)

    def test_missing_account(self):
        for method in ('GET','PUT'):
            r = self.client.request(method, '/users/gone/response-language', headers={'X-API-Key':'gone-fixture'},
                                    json={'response_language':'ja','expected_version':0})
            self.assertEqual(r.status_code, 404)

    def test_invalid_values_and_json(self):
        for lang in (' JA', 'JA', 'fr', None, False, 123, ['ko'], 'private-field'):
            r = self.edit(lang, 0)
            self.assertEqual(r.status_code, 422)
            self.assertNotIn('private-field', r.text)
        for version in (None, True, '0', -1, 1.0, MAX_VERSION+1):
            self.assertEqual(self.edit('en', version).status_code, 422)
        for body in (b'{}', b'{', b'[]', b'{"response_language":"ko"}',
                     b'{"response_language":"ko","response_language":"ja","expected_version":0}',
                     b'{"response_language":"ko","expected_version":0,"user_id":"v"}'):
            self.assertEqual(self.client.put(PATH, content=body).status_code, 422)
        self.assertEqual(self.calls, 0)

    def test_large_requests_fixed_and_chunked(self):
        body = b' ' * (MAX_BODY_BYTES+1)
        for value in (body, iter((body[:-1], body[-1:]))):
            self.assertEqual(self.client.put(PATH, content=value).status_code, 413)
        self.assertEqual(self.calls, 0)

    def test_openapi(self):
        routes = self.client.get('/openapi.json').json()['paths']['/users/{user_id}/response-language']
        self.assertEqual(set(routes), {'get','put'})
        schema = routes['put']['requestBody']['content']['application/json']['schema']
        self.assertEqual(set(schema['required']), {'response_language','expected_version'})
        self.assertFalse(schema['additionalProperties'])


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit PostgreSQL TEMP table only')
class PostgresTests(unittest.TestCase):
    def test_migration_and_real_queries(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row) as db:
            db.execute('SET LOCAL search_path=pg_temp,pg_catalog')
            db.execute('CREATE TEMP TABLE users (user_id text primary key, persona text)')
            db.execute("INSERT INTO users VALUES ('u','old')")
            self.assertEqual(db.execute("SELECT relpersistence p FROM pg_class WHERE oid='users'::regclass").fetchone()['p'], 't')
            db.execute(DDL)
            db.execute("INSERT INTO users (user_id) VALUES ('v')")
            @contextmanager
            def connection():
                with db.transaction():
                    yield db
            with make_client(connection) as client:
                self.assertEqual(client.get(PATH).json(), dict(response_language='ko', version=0))
                self.assertEqual(client.put(PATH, json=dict(response_language='ja', expected_version=0)).json(),
                                 dict(response_language='ja', version=1))
                db.execute(DDL)
                self.assertEqual(client.put(PATH, json=dict(response_language='ko', expected_version=0)).status_code, 409)
                self.assertEqual(client.get(PATH).json(), dict(response_language='ja', version=1))
                self.assertEqual(client.get('/users/v/response-language', headers={'X-API-Key':'v-fixture'}).json(),
                                 dict(response_language='ko',version=0))
                self.assertEqual(db.execute("SELECT persona FROM users WHERE user_id='u'").fetchone()['persona'],'old')
            for clause in ("response_language='invalid'", "response_language_version=-1"):
                with self.assertRaises(psycopg.errors.CheckViolation), db.transaction():
                    db.execute('UPDATE users SET ' + clause)
            db.rollback()
