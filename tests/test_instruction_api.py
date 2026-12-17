"""Offline preset library tests. The optional PostgreSQL test uses TEMP tables only."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
from threading import Event, Lock
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server.instruction_api import MAX_BODY_BYTES, MAX_PDF_BYTES, MAX_UPLOAD_BYTES, active_documents, create_router
from server.profile_api import create_router as profile_router


PATH = '/users/u/instructions'
OTHER = '/users/v/instructions'
PROFILE = '/users/u/profile'
MIGRATION = (Path(__file__).resolve().parents[1] /
             'server/migrations/012_instruction_presets.sql').read_text('utf-8')
MIGRATION += (Path(__file__).resolve().parents[1] /
              'server/migrations/013_instruction_documents.sql').read_text('utf-8')
USERS = """
    CREATE TEMP TABLE users (user_id TEXT PRIMARY KEY, user_name TEXT, robot_name TEXT,
        persona TEXT, private_data TEXT);
    INSERT INTO users VALUES ('u','기존 이름','기존 로봇',' 원래 내용 ','private-token'),
                            ('v','둘','다른 로봇','다른 내용','other-token');
"""
DRAFT = dict(user_name='하늘', robot_name='이슬', purpose='하루 정리', additional='짧게')
PRESET = dict(DRAFT, title='일상', persona='하루를 한 문장으로 정리한다.')
PDF = dict(name='참고.pdf', data=base64.b64encode(b'%PDF-1.7 fixture').decode())
WITH_DOCS = dict(PRESET, documents=[PDF], use_memory=False)


async def fake_index(documents):
    return [dict(name=doc['name'], pages=2, chunks=[
        dict(page=2, text='mocked passage', embedding=[1.0] + [0.0] * 1535)
    ]) for doc in documents]


def authenticate(user_id: str, x_api_key: str = Header(default='')):
    if x_api_key != user_id + '-fixture':
        raise HTTPException(401, 'Invalid key')


def client(connection, generate, index_documents=None):
    app = FastAPI()
    app.include_router(create_router(connection, authenticate, generate, index_documents))
    app.include_router(profile_router(connection, authenticate))
    return TestClient(app, headers={'X-API-Key': 'u-fixture'}, raise_server_exceptions=False)


class PresetScenario:
    def test_documents_save_apply_switch_isolate_and_delete(self):
        docs = [PDF, dict(PDF, name='지원서.PDF')]
        payload = dict(WITH_DOCS, documents=docs)
        before = self.client.get(PROFILE).json()
        result = self.client.post(PATH, json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        item = result.json()
        names = [dict(name=d['name'], pages=2) for d in docs]
        self.assertEqual(item, dict(PRESET, id=item['id'], documents=names, use_memory=False))
        self.assertEqual(self.client.post(PATH, json=payload).json(), item)
        for changed in (dict(payload, use_memory=True), WITH_DOCS, PRESET,
                        dict(payload, documents=[dict(PDF, data='JVBERi1h'), docs[1]])):
            self.assertEqual(self.client.post(PATH, json=changed).status_code, 409)
        self.index.assert_awaited_once_with(docs)
        self.assertEqual(self.client.get(PATH).json(), {'profile':before, 'items':[item]})
        with self.connection() as conn:
            self.assertIsNone(active_documents(conn, 'u'))
        url = PATH+'/'+item['id']
        result = self.client.post(url+'/apply', json={'expected_version':before['version']})
        self.assertEqual(result.status_code, 200, result.text)
        current = result.json()['profile']
        scope = dict(preset_id=item['id'], documents=names, use_memory=False)
        with self.connection() as conn:
            self.assertEqual(active_documents(conn, 'u'), scope)
            self.assertEqual(active_documents(conn, 'u', current), scope)
            self.assertIsNone(active_documents(conn, 'u', dict(current, user_id='v')))
            self.assertIsNone(active_documents(conn, 'u', before))
            self.assertIsNone(active_documents(conn, 'v'))
            self.assertEqual(conn.execute('SELECT COUNT(*) AS n FROM instruction_document_chunks WHERE preset_id=%s',
                                          (item['id'],)).fetchone()['n'], 2)
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertEqual(self.client.get(OTHER, headers={'X-API-Key':'v-fixture'}).json()['items'], [])
        self.assertEqual(self.client.post(PATH, json=payload).json(), item)
        self.index.assert_awaited_once()
        backup, = [i for i in result.json()['items'] if i != item]
        self.assertNotIn('documents', backup)
        self.assertNotIn('use_memory', backup)
        restored = self.client.post(PATH+'/'+backup['id']+'/apply', json={'expected_version':current['version']})
        self.assertEqual(restored.json()['profile'], before)
        with self.connection() as conn:
            self.assertIsNone(active_documents(conn, 'u', current))
            self.assertIsNone(active_documents(conn, 'u'))
        self.assertEqual(self.client.delete(url).status_code, 200)
        with self.connection() as conn:
            for table in ('instruction_documents', 'instruction_document_chunks'):
                self.assertEqual(conn.execute(f'SELECT COUNT(*) AS n FROM {table} WHERE preset_id=%s',
                                              (item['id'],)).fetchone()['n'], 0)

    def test_preview_save_apply_restore_delete(self):
        initial = self.client.get(PROFILE).json()
        request = self.client.get(PATH)
        self.assertEqual(request.headers['cache-control'], 'private, no-store')
        self.assertEqual(request.json(), {'profile': initial, 'items': []})
        preview = self.client.post(PATH+'/generate', json=dict(DRAFT, purpose=' 하루 정리 '))
        self.assertEqual(preview.json(), {'persona': PRESET['persona']})
        self.assertEqual(preview.headers['cache-control'], 'private, no-store')
        self.generate.assert_awaited_once_with(**DRAFT)
        self.assertEqual(self.client.get(PATH).json(), request.json())
        saved = self.client.post(PATH, json=dict(PRESET, title=' 일상 '))
        self.assertEqual(saved.status_code, 200, saved.text)
        item = saved.json()
        self.assertEqual(item, dict(PRESET, id=str(UUID(item['id']))))
        self.assertEqual(self.client.get(PROFILE).json(), initial)
        self.assertEqual(self.client.post(PATH, json=PRESET).json(), item)
        self.assertEqual(self.client.post(PATH, json=dict(PRESET, title='다른 제목')).status_code, 409)
        url = PATH+'/'+item['id']
        old = {'expected_version': initial['version']}
        result = self.client.post(url+'/apply', json=old)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), self.client.get(PATH).json())
        state = result.json()
        self.assertEqual(state['profile'], self.client.get(PROFILE).json())
        for key in ('robot_name', 'user_name', 'persona'):
            self.assertEqual(state['profile'][key], item[key])
        self.assertEqual(len(state['items']), 2)
        backup, = [i for i in state['items'] if i != item]
        self.assertEqual(backup['persona'], initial['persona'])
        self.assertEqual(self.client.post(url+'/apply', json=old).status_code, 409)
        self.assertEqual(self.client.delete(url).status_code, 409)
        current = dict(expected_version=state['profile']['version'])
        self.assertEqual(self.client.post(url+'/apply', json=current).json(), state)
        restored = self.client.post(PATH+'/'+backup['id']+'/apply', json=current)
        self.assertEqual(restored.json()['profile'], initial)
        self.assertEqual(len(restored.json()['items']), 2)
        self.assertEqual(self.client.delete(url).json(), {'profile': initial, 'items': [backup]})
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(self.client.get(OTHER, headers={'X-API-Key':'v-fixture'}).json()['items'], [])


class InstructionTests(PresetScenario, unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:', check_same_thread=False)
        self.addCleanup(self.db.close)
        self.db.row_factory = lambda cur, row: dict(zip([col[0] for col in cur.description], row))
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript(USERS.replace('TEMP TABLE', 'TABLE') + MIGRATION + MIGRATION)
        self.lock = Lock()
        self.fail = False
        self.generate = AsyncMock(return_value=PRESET['persona'])
        self.index = AsyncMock(side_effect=fake_index)
        self.client = client(self.connection, self.generate, self.index)
        self.addCleanup(self.client.close)

    @contextmanager
    def connection(self):
        with self.lock, self.db:
            yield self

    def execute(self, sql, args):
        cursor = self.db.execute(sql.replace('%s', '?').replace(' FOR UPDATE', '').replace(' FOR SHARE', ''), args)
        if self.fail and 'UPDATE users' in sql:
            cursor.close()  # Release SQLite's pending RETURNING row before simulating rollback.
            raise RuntimeError('Simulated transaction failure')
        return cursor

    def test_generate_with_pdfs_does_not_index_or_store(self):
        inputs = dict(DRAFT, documents=[PDF], use_memory=True)
        r = self.client.post(PATH+'/generate', json=inputs)
        self.assertEqual(r.json(), {'persona': PRESET['persona']})
        self.generate.assert_awaited_once_with(**inputs)
        self.index.assert_not_awaited()
        self.assertEqual(self.client.get(PATH).json()['items'], [])
        self.assertEqual(self.client.post(OTHER+'/generate', json=inputs).status_code, 401)
        self.assertEqual(self.client.post(OTHER, json=WITH_DOCS).status_code, 401)
        self.generate.assert_awaited_once()
        self.index.assert_not_awaited()

    def test_invalid_attachment_pairs_names_and_content_are_private(self):
        bad_files = [
            [], [PDF, PDF], [dict(PDF, name=f'{n}.pdf') for n in range(4)],
            [dict(PDF, id='unexpected')], [dict(PDF, data='JVBERi1h\n')],
            [dict(PDF, data='bm90LXBkZg==')], [dict(PDF, data='JVBERi1=')],
            [dict(PDF, data='')], [dict(PDF, data='data:application/pdf;base64,' + PDF['data'])],
            *([dict(PDF, name=n)] for n in (' ', '.pdf', '../x.pdf', 'x\\y.pdf', 'c:x.pdf',
                                           'a.txt', 'x'*117+'.pdf', 'x\x00.pdf')),
        ]
        for options in ([{'documents': docs, 'use_memory':False} for docs in bad_files] +
                        [{'use_memory':True}, {'documents':[PDF]}, {'use_memory':None, 'documents':None},
                         {'use_memory':1, 'documents':[PDF]}, {'use_memory':'false', 'documents':[PDF]}]):
            for url, base in [(PATH, PRESET), (PATH+'/generate', DRAFT)]:
                request = dict(base, additional='private-marker', **options)
                response = self.client.post(url, json=request)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertNotIn('private-marker', response.text)
                self.assertNotIn(PDF['data'], response.text)
        self.index.assert_not_awaited()
        self.generate.assert_not_awaited()

    def test_pdf_size_and_request_caps(self):
        full = dict(PDF, data=base64.b64encode(b'%PDF-' + b' ' * (MAX_PDF_BYTES-5)).decode())
        large = dict(DRAFT, documents=[full], use_memory=False)
        self.assertEqual(self.client.post(PATH+'/generate', json=large).status_code, 200)
        self.generate.assert_awaited_once()
        extra = dict(PDF, name='2.pdf')
        too_many_bytes = dict(WITH_DOCS, documents=[full, extra])
        self.assertEqual(self.client.post(PATH, json=too_many_bytes).status_code, 413)
        for url in (PATH, PATH+'/generate'):
            r = self.client.post(url, content='{}', headers={'Content-Length':str(MAX_UPLOAD_BYTES+1)})
            self.assertEqual(r.status_code, 413)
        self.assertEqual(self.client.post(PATH+'/x/apply', content=' '*MAX_BODY_BYTES+'x').status_code, 413)
        self.index.assert_not_awaited()
        self.generate.assert_awaited_once()

    def test_same_profile_across_users_resolves_only_own_files(self):
        for uid, url in [('u', PATH), ('v', OTHER)]:
            auth = {'X-API-Key': uid+'-fixture'}
            preset = dict(WITH_DOCS, documents=[dict(PDF, name=uid+'.pdf')], use_memory=(uid=='v'))
            initial = self.client.get(url, headers=auth).json()['profile']
            conflict = dict(preset, user_name=initial['user_name'], robot_name=initial['robot_name'],
                            persona=initial['persona'].strip())
            if uid == 'v':
                self.assertEqual(self.client.post(url, headers=auth, json=conflict).status_code, 409)
            item = self.client.post(url, headers=auth, json=preset).json()
            response = self.client.post(url+'/'+item['id']+'/apply', headers=auth,
                                        json={'expected_version':initial['version']})
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.index.await_count, 2)
        with self.connection() as conn:
            for uid in ('u','v'):
                scope = active_documents(conn, uid)
                self.assertEqual(scope['documents'][0]['name'], uid+'.pdf')
                self.assertIs(scope['use_memory'], uid=='v')
        profile = self.client.get(PROFILE).json()
        self.client.patch(PROFILE, json=dict(expected_version=profile['version'], user_name='new',
                                             persona=profile['persona'], robot_name=profile['robot_name']))
        with self.connection() as conn:
            self.assertIsNone(active_documents(conn, 'u'))
            self.assertIsNotNone(active_documents(conn, 'v'))

    def test_failure_and_rollback_for_document_index(self):
        before = self.client.get(PATH).json()
        self.index.side_effect = HTTPException(422, 'Cannot index')
        self.assertEqual(self.client.post(PATH, json=WITH_DOCS).status_code, 422)
        self.index.side_effect = None
        for invalid in ([], [{'name': PDF['name'], 'pages':1, 'chunks':[]}],
                        [{'name': PDF['name'], 'pages':1,
                          'chunks':[{'page':2,'text':'marker','embedding':[0.0]*1536}]}]):
            self.index.return_value = invalid
            r = self.client.post(PATH, json=WITH_DOCS)
            self.assertEqual(r.status_code, 502)
            self.assertNotIn('marker', r.text)
        self.index.side_effect = fake_index
        self.db.execute("""CREATE TRIGGER simulate_failure BEFORE INSERT ON instruction_document_chunks
            BEGIN SELECT RAISE(ABORT, 'failed'); END""")
        self.assertEqual(self.client.post(PATH, json=WITH_DOCS).status_code, 500)
        self.assertEqual(self.client.get(PATH).json(), before)
        self.assertEqual(self.db.execute('SELECT COUNT(*) AS n FROM instruction_documents').fetchone()['n'], 0)

    def test_account_lock_released_and_profile_rechecked_during_index(self):
        target = {k:PRESET[k] for k in ('user_name','robot_name','persona')}

        async def concurrent_edit(documents):
            # Simulate a manual profile change between validation and insertion.
            self.assertFalse(self.lock.locked())
            version = self.client.get(PROFILE).json()['version']
            r = self.client.patch(PROFILE, json=dict(target, expected_version=version))
            self.assertEqual(r.status_code, 200)
            return await fake_index(documents)

        self.index.side_effect = concurrent_edit
        self.assertEqual(self.client.post(PATH, json=WITH_DOCS).status_code, 409)
        self.assertEqual(self.client.get(PATH).json()['items'], [])
        with self.connection() as conn:
            self.assertIsNone(active_documents(conn, 'u'))

    def test_account_and_item_ownership(self):
        for method, path in [('GET',''), ('POST',''), ('POST','/generate'),
                             ('POST','/1/apply'), ('DELETE','/1')]:
            self.assertEqual(self.client.request(method, OTHER+path, json=PRESET).status_code, 401)
        self.generate.assert_not_awaited()
        key = {'X-API-Key':'v-fixture'}
        item = self.client.post(OTHER, headers=key, json=PRESET).json()
        before = self.client.get(PATH)
        self.assertNotIn('private-token', before.text)
        self.assertEqual(before.json()['items'], [])
        url = PATH+'/'+item['id']
        version = dict(expected_version=before.json()['profile']['version'])
        self.assertEqual(self.client.post(url+'/apply', json=version).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(self.client.get(OTHER, headers=key).json()['items'], [item])
        self.assertEqual(self.client.get(PATH).json(), before.json())

    def test_private_strict_validation(self):
        for field, value in [('user_name', ' '), ('robot_name', 'a'*81), ('purpose', 'a'*501),
                             ('additional', 'a'*1501), ('persona', 'a'*2001), ('title', 'a'*61),
                             ('persona', '\x00'), ('title', '\ud800'), ('persona', True),
                             ('id', 'extra'), ('user_id', 'u')]:
            body = dict(PRESET, user_name='secret-marker')
            body[field] = value
            result = self.client.post(PATH, content=json.dumps(body))
            self.assertEqual(result.status_code, 422, field)
            self.assertNotIn('secret-marker', result.text)
        for bad in ['', 'null', '{"bad":', '[]', '{"title":"extra",'+json.dumps(PRESET)[1:]]:
            self.assertEqual(self.client.post(PATH, content=bad).status_code, 422)
        blank = dict(DRAFT, purpose='')
        self.assertEqual(self.client.post(PATH+'/generate', json=blank).status_code, 422)
        self.generate.assert_not_awaited()
        self.assertEqual(self.client.get(PATH).json()['items'], [])
        manual = self.client.post(PATH, json=dict(PRESET, purpose='', additional=''))
        self.assertEqual(manual.status_code, 200)
        for invalid in ('a'*63, 'x'*64, 'a'*64+'\n', ' '+'a'*64, 1, None):
            result = self.client.post(PATH+'/'+manual.json()['id']+'/apply', json={'expected_version':invalid})
            self.assertEqual(result.status_code, 422)

    def test_body_limit(self):
        size = MAX_BODY_BYTES + 1
        oversized = self.client.post(PATH+'/generate', content='{}', headers={'Content-Length':str(size)})
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(self.client.post(PATH, content=iter([b' '*MAX_BODY_BYTES, b' '])).status_code, 413)
        self.generate.assert_not_awaited()

    def test_per_user_generation_guard_and_failure_release(self):
        entered, release = Event(), Event()

        async def generate(**fields):
            if fields['robot_name'] == '이슬':
                entered.set()
                await asyncio.to_thread(release.wait, 5)
                raise HTTPException(503, 'Unavailable')
            return ' 결과 '

        self.generate.side_effect = generate
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.client.post, PATH+'/generate', json=DRAFT)
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.client.post(PATH+'/generate', json=DRAFT).status_code, 429)
                test = dict(DRAFT, robot_name='아침')
                other = self.client.post(OTHER+'/generate', json=test, headers={'X-API-Key':'v-fixture'})
                self.assertEqual(other.json(), {'persona':'결과'})
            finally:
                release.set()
            self.assertEqual(pending.result().status_code, 503)
        self.assertEqual(self.client.post(PATH+'/generate', json=test).json(), {'persona':'결과'})
        self.assertEqual(self.client.get(PATH).json()['items'], [])

    def test_rollback_and_manual_edit_conflict(self):
        item = self.client.post(PATH, json=PRESET).json()
        url = PATH+'/'+item['id']+'/apply'
        before = self.client.get(PATH).json()
        version = dict(expected_version=before['profile']['version'])
        self.fail = True
        self.assertEqual(self.client.post(url, json=version).status_code, 500)
        self.fail = False
        self.assertEqual(self.client.get(PATH).json(), before)
        manual = dict(version, robot_name='나비', user_name='지유', persona='다른 기기에서 바꿈')
        edited = self.client.patch(PROFILE, json=manual).json()
        self.assertEqual(self.client.post(url, json=version).status_code, 409)
        self.assertEqual(self.client.get(PATH).json(), {'items':[item], 'profile':edited})

    def test_incomplete_and_oversized_legacy_profiles(self):
        item = self.client.post(PATH, json=PRESET).json()
        url = PATH+'/'+item['id']+'/apply'
        self.db.execute("UPDATE users SET persona=? WHERE user_id='u'", ('글'*2001,))
        before = self.client.get(PATH).json()
        blocked = self.client.post(url, json=dict(expected_version=before['profile']['version']))
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(self.client.get(PATH).json(), before)
        self.db.execute("UPDATE users SET persona=NULL WHERE user_id='u'")
        empty = self.client.get(PROFILE).json()
        applied = self.client.post(url, json=dict(expected_version=empty['version'])).json()
        self.assertEqual(applied['items'], [item])
        self.assertEqual(applied['profile']['persona'], PRESET['persona'])

    def test_invalid_generation_is_never_stored(self):
        original = self.client.get(PATH).json()
        for output in (' ', '넘'*2001, 'a\x00b', None):
            self.generate.return_value = output
            bad = self.client.post(PATH+'/generate', json=DRAFT)
            self.assertEqual(bad.status_code, 502)
        self.assertEqual(self.client.get(PATH).json(), original)

    def test_quota_backup_and_concurrent_selection(self):
        with patch('server.instruction_api.MAX_PRESETS', 2):
            items = [self.client.post(PATH, json=dict(PRESET, persona=str(n))).json() for n in range(2)]
            self.assertEqual(self.client.post(PATH, json=PRESET).status_code, 429)
            version = self.client.get(PROFILE).json()['version']
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda item: self.client.post(PATH+'/'+item['id']+'/apply',
                                    json=dict(expected_version=version)).status_code, items))
            self.assertEqual(sorted(results), [200, 409])
            self.assertEqual(len(self.client.get(PATH).json()['items']), 3)
            inactive = items[results.index(409)]
            self.assertEqual(self.client.delete(PATH+'/'+inactive['id']).status_code, 200)


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table PostgreSQL test')
class PgInstructionTests(PresetScenario, unittest.TestCase):
    def test_real_vector_query_is_scoped_by_owner_and_preset(self):
        item = self.client.post(PATH, json=WITH_DOCS).json()
        version = self.client.get(PROFILE).json()['version']
        applied = self.client.post(PATH+'/'+item['id']+'/apply', json={'expected_version':version})
        self.assertEqual(applied.status_code, 200)
        vector = json.dumps([1] + [0] * 1535)
        with self.connection() as conn:
            pid = active_documents(conn, 'u')['preset_id']
            sql = """SELECT d.name,c.page,c.text,
                            1 - (c.embedding OPERATOR(public.<=>) %s::public.vector) AS similarity
                     FROM instruction_document_chunks c
                     JOIN instruction_documents d USING (preset_id,doc_index)
                     JOIN instruction_presets p ON p.id=c.preset_id
                     WHERE p.user_id=%s AND c.preset_id=%s"""
            self.assertEqual(conn.execute(sql, (vector, 'u', pid)).fetchall(),
                             [dict(name=PDF['name'], page=2, text='mocked passage', similarity=1.0)])
            self.assertEqual(conn.execute(sql, (vector, 'v', pid)).fetchall(), [])

    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(conn.close)
        self.addCleanup(conn.rollback)
        conn.execute('SET LOCAL search_path TO pg_temp, pg_catalog')
        conn.execute(USERS)
        ddl = MIGRATION.replace('CREATE TABLE IF NOT EXISTS', 'CREATE TEMP TABLE IF NOT EXISTS')
        ddl = ddl.replace('VECTOR(1536)', 'public.vector(1536)')
        conn.execute(ddl)
        conn.execute(ddl)
        for name in ('users', 'instruction_presets', 'instruction_documents', 'instruction_document_chunks'):
            self.assertTrue(conn.execute("SELECT relpersistence='t' AND relnamespace=pg_my_temp_schema() "
                                         "AS isolated FROM pg_class WHERE oid=%s::regclass", (name,)).fetchone()['isolated'])

        @contextmanager
        def connection():
            with conn.transaction():
                yield conn

        self.connection = connection
        self.generate = AsyncMock(return_value=PRESET['persona'])
        self.index = AsyncMock(side_effect=fake_index)
        self.client = client(connection, self.generate, self.index)
        self.addCleanup(self.client.close)
