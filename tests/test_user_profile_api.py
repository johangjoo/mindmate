"""Profile edits use mock rows or isolated TEMP tables, never production rows."""
from contextlib import contextmanager
import copy
import hashlib
import json
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server.profile_api import MAX_PROFILE_BODY_BYTES, create_router, profile_snapshot


def fixture(user_id='u'):
    return dict(user_id=user_id, user_name='기존 이름', robot_name=None, persona=' ',
                api_key=user_id+'-fixture-secret', age=25, location='fixture location')


def auth(user_id: str, x_api_key: str = Header(default='')):
    if x_api_key != user_id+'-test':
        raise HTTPException(401, 'Invalid key')


def app_client(connection):
    app = FastAPI()
    app.include_router(create_router(connection, auth))
    return TestClient(app, headers={'X-API-Key': 'u-test'}, raise_server_exceptions=False)


class Cursor:
    def __init__(self, row):
        self.row = copy.deepcopy(row)

    def fetchone(self):
        return self.row


class FakeDatabase:
    def __init__(self):
        self.rows = {'u': fixture(), 'other': fixture('other')}
        self.calls = []
        self.fail_update = False
        self.commits = self.rollbacks = 0

    @contextmanager
    def connection(self):
        old = copy.deepcopy(self.rows)
        try:
            yield self
        except BaseException:
            self.rows = old
            self.rollbacks += 1
            raise
        else:
            self.commits += 1

    def execute(self, query, args):
        query = ' '.join(query.split())
        self.calls.append((query, args))
        if query.startswith('SELECT user_id, user_name, robot_name, persona FROM users WHERE user_id=%s'):
            return Cursor(self.rows.get(args[0]))
        if query.startswith('UPDATE users SET user_name=%s, robot_name=%s, persona=%s WHERE user_id=%s RETURNING'):
            user_name, robot_name, persona, user_id = args
            self.rows[user_id].update(user_name=user_name, robot_name=robot_name, persona=persona)
            if self.fail_update:
                raise RuntimeError('fixture failure')
            return Cursor(self.rows[user_id])
        raise AssertionError('Unexpected SQL')


class ProfileApiTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.client = app_client(self.db.connection)
        self.addCleanup(self.client.close)

    def payload(self, **changes):
        value = dict(user_name=' 새 이름 ', robot_name=' 봄봇 ', persona=' 존댓말로 짧게 답해줘. ',
                     expected_version=profile_snapshot(self.db.rows['u'])['version'])
        value.update(changes)
        return value

    def edit(self, **changes):
        return self.client.patch('/users/u/profile', json=self.payload(**changes))

    def test_get_preserves_legacy_null_whitespace_and_never_returns_key(self):
        result = self.client.get('/users/u/profile')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['cache-control'], 'private, no-store')
        body = result.json()
        self.assertEqual(set(body), {'user_id', 'user_name', 'robot_name', 'persona', 'profile_complete', 'version'})
        self.assertIsNone(body['robot_name'])
        self.assertEqual(body['persona'], ' ')
        self.assertFalse(body['profile_complete'])
        self.assertNotIn('fixture-secret', result.text)
        self.assertTrue(all(not query.startswith('UPDATE') for query, _ in self.db.calls))

    def test_existing_complete_profile_is_preserved(self):
        self.db.rows['u'].update(user_name='  예전 이름  ', robot_name=' 기존봇 ', persona=' 기존 말투 ')
        before = copy.deepcopy(self.db.rows)
        body = self.client.get('/users/u/profile').json()
        self.assertTrue(body['profile_complete'])
        self.assertEqual(body['user_name'], '  예전 이름  ')
        self.assertEqual(self.db.rows, before)

    def test_canonical_version_uses_only_stored_three_values(self):
        row = fixture()
        canonical = '{"persona":" ","robot_name":null,"user_name":"기존 이름"}'
        expected = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
        self.assertEqual(profile_snapshot(row)['version'], expected)
        row.update(user_id='other', api_key='changed', age=50)
        self.assertEqual(profile_snapshot(row)['version'], expected)
        row['persona'] = None
        self.assertNotEqual(profile_snapshot(row)['version'], expected)

    def test_patch_trims_all_three_atomically_and_isolates_account(self):
        before = copy.deepcopy(self.db.rows)
        old_version = profile_snapshot(before['u'])['version']
        result = self.edit()
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['user_name'], body['robot_name'], body['persona']),
                         ('새 이름', '봄봇', '존댓말로 짧게 답해줘.'))
        self.assertTrue(body['profile_complete'])
        self.assertNotEqual(body['version'], old_version)
        self.assertEqual(self.db.rows['other'], before['other'])
        for key in ('api_key', 'user_id', 'age', 'location'):
            self.assertEqual(self.db.rows['u'][key], before['u'][key])
        self.assertEqual(len(self.db.calls), 2)
        self.assertTrue(self.db.calls[0][0].endswith('FOR UPDATE'))
        self.assertTrue(self.db.calls[1][0].startswith('UPDATE users SET user_name=%s, robot_name=%s, persona=%s'))
        self.assertEqual(self.db.commits, 1)
        self.assertEqual(body, self.client.get('/users/u/profile').json())

    def test_cross_account_and_missing_auth_rejected_before_database(self):
        for method in ('get', 'patch'):
            for path, key in [('/users/u/profile', ''), ('/users/other/profile', 'u-test')]:
                response = self.client.request(method, path, headers={'X-API-Key': key},
                                               json=self.payload() if method == 'patch' else None)
                self.assertEqual(response.status_code, 401)
        self.assertEqual(self.db.calls, [])

    def test_unknown_user_returns_404(self):
        for method in ('get', 'patch'):
            response = self.client.request(method, '/users/missing/profile',
                headers={'X-API-Key': 'missing-test'}, json=self.payload() if method == 'patch' else None)
            self.assertEqual(response.status_code, 404)

    def test_stale_version_does_not_overwrite(self):
        stale = self.payload()
        self.assertEqual(self.edit().status_code, 200)
        before = copy.deepcopy(self.db.rows)
        self.assertEqual(self.client.patch('/users/u/profile', json=stale).status_code, 409)
        self.assertEqual(self.db.rows, before)
        self.assertEqual(sum(query.startswith('UPDATE') for query, _ in self.db.calls), 1)

    def test_failed_update_rolls_back_all_fields(self):
        self.db.fail_update = True
        before = copy.deepcopy(self.db.rows)
        self.assertEqual(self.edit().status_code, 500)
        self.assertEqual(self.db.rows, before)
        self.assertEqual(self.db.rollbacks, 1)

    def test_required_fields_cannot_be_omitted(self):
        for key in ('user_name', 'robot_name', 'persona', 'expected_version'):
            with self.subTest(field=key):
                value = self.payload()
                del value[key]
                self.assertEqual(self.client.patch('/users/u/profile', json=value).status_code, 422)
        self.assertEqual(self.db.calls, [])

    def test_null_blank_wrong_types_and_over_limit_rejected_without_writes(self):
        for key, maximum in [('user_name', 80), ('robot_name', 80), ('persona', 2000)]:
            for value in (None, '', ' \n\t　', 12, True, [], {}, '가'*(maximum+1), 'nul\x00text', '\ud800'):
                with self.subTest(field=key, kind=type(value).__name__):
                    payload = self.payload(**{key: value})
                    result = self.client.patch('/users/u/profile', content=json.dumps(payload),
                                               headers={'Content-Type': 'application/json'})
                    self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(self.db.calls, [])

    def test_unicode_and_maximum_lengths_are_accepted_after_trim(self):
        result = self.edit(user_name=' '+('가'*80)+' ', robot_name=' '+('🤖'*80)+' ',
                           persona=' '+('答'*2000)+' ')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(result.json()['user_name']), 80)
        self.assertEqual(len(result.json()['robot_name']), 80)
        self.assertEqual(len(result.json()['persona']), 2000)

    def test_uppercase_digest_accepted_but_padded_or_invalid_digest_rejected(self):
        digest = self.payload()['expected_version']
        self.assertEqual(self.edit(expected_version=digest.upper()).status_code, 200)
        for value in (None, 1, 'a'*63, 'b'*65, 'g'*64, ' '+digest, digest+'\n'):
            with self.subTest(kind=type(value).__name__):
                self.assertEqual(self.edit(expected_version=value).status_code, 422)

    def test_unknown_fields_and_invalid_json_do_not_echo_private_input(self):
        for key in ('api_key', 'user_id', 'age', 'profile_complete', 'version'):
            result = self.edit(**{key: 'private-input-marker'})
            self.assertEqual(result.status_code, 422)
            self.assertNotIn('private-input-marker', result.text)
        for body in ('', 'not json', '[]', 'null', '"text"', '{"bad":'):
            self.assertEqual(self.client.patch('/users/u/profile', content=body).status_code, 422)
        self.assertEqual(self.db.calls, [])

    def test_oversize_content_length_and_stream_are_rejected(self):
        result = self.client.patch('/users/u/profile', content='{}',
                                  headers={'Content-Length': str(MAX_PROFILE_BODY_BYTES+1)})
        self.assertEqual(result.status_code, 413)
        def chunks():
            yield b' ' * (MAX_PROFILE_BODY_BYTES//2)
            yield b' ' * (MAX_PROFILE_BODY_BYTES//2+1)
        self.assertEqual(self.client.patch('/users/u/profile', content=chunks()).status_code, 413)
        self.assertEqual(self.db.calls, [])

    def test_openapi_documents_required_edit_fields(self):
        body = self.client.get('/openapi.json').json()['paths']['/users/{user_id}/profile']['patch']['requestBody']
        self.assertTrue(body['required'])
        schema = body['content']['application/json']['schema']
        self.assertEqual(set(schema['required']), {'user_name', 'robot_name', 'persona', 'expected_version'})
        self.assertFalse(schema['additionalProperties'])


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table DB check')
class ProfileDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.conn.execute('''CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY, user_name TEXT NOT NULL,
            robot_name TEXT, persona TEXT, api_key TEXT, age INT, location TEXT)''')
        self.conn.execute("INSERT INTO users VALUES ('u','old',NULL,' ','fixture-private',25,'place'),"
                          "('other','other','robot','style','other-private',30,'other-place')")
        # Explicitly verify that every unqualified users query resolves to our TEMP relation.
        identity = self.conn.execute("SELECT relpersistence FROM pg_class WHERE oid='users'::regclass").fetchone()
        self.assertEqual(identity['relpersistence'], 't')
        @contextmanager
        def connection():
            with self.conn.transaction():
                yield self.conn
        self.client = app_client(connection)
        self.addCleanup(self.client.close)

    def rows(self):
        return self.conn.execute('SELECT * FROM users ORDER BY user_id').fetchall()

    def test_real_atomic_edit_conflict_and_other_columns(self):
        before = self.rows()
        old = self.client.get('/users/u/profile').json()
        value = dict(user_name=' 새 이름 ', robot_name=' 새 로봇 ', persona=' 존댓말 ', expected_version=old['version'])
        result = self.client.patch('/users/u/profile', json=value)
        self.assertEqual(result.status_code, 200, result.text)
        after = self.rows()
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[1], dict(before[1], user_name='새 이름', robot_name='새 로봇', persona='존댓말'))
        self.assertTrue(result.json()['profile_complete'])
        self.assertEqual(self.client.patch('/users/u/profile', json=value).status_code, 409)
        self.assertEqual(self.rows(), after)

    def test_exception_after_update_rolls_back_transaction(self):
        before = self.rows()
        old = self.client.get('/users/u/profile').json()
        value = dict(user_name='new', robot_name='robot', persona='style', expected_version=old['version'])
        real_snapshot = profile_snapshot
        def fail_after_update(row):
            if row['user_name'] == 'new':
                raise RuntimeError('fixture post-update failure')
            return real_snapshot(row)
        with patch('server.profile_api.profile_snapshot', side_effect=fail_after_update):
            self.assertEqual(self.client.patch('/users/u/profile', json=value).status_code, 500)
        self.assertEqual(self.rows(), before)


if __name__ == '__main__':
    unittest.main()
