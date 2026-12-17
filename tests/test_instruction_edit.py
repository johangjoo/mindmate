"""Preset edits using fake embeddings and the isolated instruction API fixtures."""
import base64
import json
import os
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from server.instruction_api import active_documents, create_router
from server.numbered_questions import numbered_results

if __package__:
    from . import test_instruction_api as fixture
else:
    import test_instruction_api as fixture


PATH, PRESET, PDF = fixture.PATH, fixture.PRESET, fixture.PDF
EDIT = PATH + '/edit'


class EditScenario:
    def library(self):
        response = self.client.get(PATH)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def save(self, payload, *, apply=False):
        saved = self.client.post(PATH, json=payload)
        self.assertEqual(saved.status_code, 200, saved.text)
        item = saved.json()
        if apply:
            version = self.library()['profile']['version']
            applied = self.client.post(PATH + '/' + item['id'] + '/apply', json={'expected_version': version})
            self.assertEqual(applied.status_code, 200, applied.text)
        return item

    def request(self, source=None, **changes):
        values = source or PRESET
        fields = {k: values[k] for k in ('title', 'user_name', 'robot_name', 'persona')}
        fields.update(source_id=values.get('id'), expected_version=self.library()['profile']['version'],
                      document_source_id=values['id'] if values.get('documents') else None,
                      use_memory=values.get('use_memory', False))
        return {**fields, **changes}

    def edit(self, payload):
        response = self.client.post(EDIT, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'private, no-store')
        self.assertNotIn('mocked passage', response.text)
        self.assertNotIn(PDF['data'], response.text)
        self.assertNotIn('embedding', response.text)
        state = response.json()
        self.assertEqual(state, self.library())
        fields = ('user_name', 'robot_name', 'persona')
        for key in fields:
            self.assertEqual(state['profile'][key], payload[key])
        item, = [i for i in state['items'] if all(i[k] == payload[k] for k in fields)]
        self.assertEqual(item['title'], payload['title'])
        self.assertEqual(item['id'], str(UUID(item['id'])))
        self.assertNotIn(payload['source_id'], [i['id'] for i in state['items']])
        with self.connection() as conn:
            scope = active_documents(conn, 'u', state['profile'])
        if 'documents' in item:
            self.assertEqual(scope, dict(preset_id=item['id'], documents=item['documents'],
                                         use_memory=payload['use_memory']))
            self.assertIs(item['use_memory'], payload['use_memory'])
        else:
            self.assertNotIn('use_memory', item)
            self.assertIsNone(scope)
        self.generate.assert_not_awaited()
        return item

    def index_rows(self, item):
        with self.connection() as conn:
            return conn.execute('''SELECT d.doc_index, d.name, d.pages, d.source_sha256,
                c.chunk_index, c.page, c.text, CAST(c.embedding AS TEXT) AS embedding
                FROM instruction_documents d JOIN instruction_document_chunks c USING (preset_id,doc_index)
                WHERE d.preset_id=%s ORDER BY d.doc_index, c.chunk_index''', (item['id'],)).fetchall()

    def test_edit_names_and_prompt_relinks_all_existing_pdfs_without_reindexing(self):
        docs = [PDF, dict(PDF, name='둘째.pdf')]
        source = self.save(dict(fixture.WITH_DOCS, documents=docs), apply=True)
        original = self.index_rows(source)
        self.assertEqual(len(original), 2)
        before = self.library()
        request = self.request(source, robot_name='형주', user_name='다른 이름', title='수정본',
                               persona='한 번에 한 질문만 한다.', use_memory=True)
        result = self.edit(request)
        self.assertEqual(result['documents'], source['documents'])
        for field in ('purpose', 'additional'):
            self.assertEqual(result[field], source[field])
        self.assertEqual(self.index_rows(source), [])
        self.assertEqual(self.index_rows(result), original)
        self.assertEqual(len(self.library()['items']), len(before['items']))
        self.assertNotEqual(self.library()['profile']['version'], before['profile']['version'])
        self.index.assert_awaited_once_with(docs)

    def test_attach_from_another_preset_keeps_both_indexes_independent(self):
        donor = self.save(fixture.WITH_DOCS)
        original = self.index_rows(donor)
        source = self.save(dict(PRESET, persona='질문만 한다.', purpose='다른 용도', additional='번호순'),
                           apply=True)
        updated = self.edit(self.request(source, document_source_id=donor['id'], use_memory=True))
        self.assertEqual(updated['purpose'], source['purpose'])
        self.assertEqual(updated['additional'], source['additional'])
        self.assertEqual(updated['documents'], donor['documents'])
        self.assertIn(donor, self.library()['items'])
        self.assertEqual(self.index_rows(donor), original)
        self.assertEqual(self.index_rows(updated), original)
        self.assertEqual(self.client.delete(PATH + '/' + donor['id']).status_code, 200)
        self.assertEqual(self.index_rows(updated), original)
        self.index.assert_awaited_once()

    def test_replace_with_uploaded_pdf_then_remove_documents(self):
        source = self.save(fixture.WITH_DOCS, apply=True)
        renamed = dict(name='개정본.pdf', data=base64.b64encode(b'%PDF-1.7 ' + b'x' * 40000).decode())
        self.index.reset_mock()
        updated = self.edit(self.request(source, document_source_id=None, documents=[renamed], use_memory=True))
        self.index.assert_awaited_once_with([renamed])
        self.assertEqual(updated['documents'], [dict(name=renamed['name'], pages=2)])
        self.assertEqual(self.index_rows(source), [])
        self.assertEqual(len(self.index_rows(updated)), 1)
        detached = self.edit(self.request(updated, document_source_id=None, use_memory=False))
        self.assertNotIn('documents', detached)
        self.assertEqual(self.index_rows(updated), [])
        self.index.assert_awaited_once()

    def test_unlisted_current_profile_can_be_saved_and_cannot_bypass_existing_item(self):
        item = self.edit(self.request())
        self.assertNotIn('documents', item)
        self.assertEqual((item['purpose'], item['additional']), ('', ''))
        before = self.library()
        rejected = self.client.post(EDIT, json=self.request(persona='무단 중복'))
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(self.library(), before)
        self.index.assert_not_awaited()

    def test_edit_inactive_item_backs_up_unlisted_current_profile(self):
        source = self.save(fixture.WITH_DOCS)
        previous = self.library()['profile']
        updated = self.edit(self.request(source, persona='답변을 듣고 평가한다.'))
        backup, = [row for row in self.library()['items'] if row['id'] != updated['id']]
        for field in ('user_name', 'robot_name', 'persona'):
            self.assertEqual(backup[field], previous[field])
        self.assertNotIn('documents', backup)
        self.assertEqual(updated['documents'], source['documents'])
        self.index.assert_awaited_once()

    def test_recover_pdf_for_current_text_after_legacy_manual_profile_edit(self):
        self.index.side_effect = None
        self.index.return_value = [dict(name=PDF['name'], pages=24, chunks=[
            dict(page=(n + 1) // 2, text=f'{n} 번 질문\n練習問題 {n}\n{n} 번 답변\n정답 예시',
                 embedding=[1.0] + [0.0] * 1535) for n in range(1, 49)])]
        donor = self.save(fixture.WITH_DOCS, apply=True)
        manual = dict(user_name=donor['user_name'], robot_name=donor['robot_name'], persona='기존 앱에서 고친 문장')
        previous = self.library()['profile']
        response = self.client.patch(fixture.PROFILE, json=dict(manual, expected_version=previous['version']))
        self.assertEqual(response.status_code, 200)
        with self.connection() as conn:
            self.assertIsNone(active_documents(conn, 'u'))
        restored = self.edit(self.request(document_source_id=donor['id'], **manual))
        self.assertIs(restored['use_memory'], False)
        copied = self.index_rows(restored)
        self.assertEqual(copied, self.index_rows(donor))
        self.assertEqual(len(copied), 48)
        for n in range(1, 49):
            hit, = numbered_results(copied, f'{n}번')
            self.assertEqual(hit['page'], (n + 1) // 2)
            self.assertEqual(hit['excerpt'], f'{n} 번 질문\n練習問題 {n}')
        self.assertIn(donor, self.library()['items'])
        self.index.assert_awaited_once()

    def test_bare_preset_cannot_supply_documents(self):
        bare = self.save(PRESET)
        source = self.save(dict(fixture.WITH_DOCS, persona='매일 한 질문'), apply=True)
        before = self.library()
        body = self.request(source, document_source_id=bare['id'])
        self.assertEqual(self.client.post(EDIT, json=body).status_code, 409)
        self.assertEqual(self.library(), before)
        self.index.assert_awaited_once()

    def test_stale_pdf_only_edit_cannot_overwrite_replaced_uuid(self):
        source = self.save(fixture.WITH_DOCS, apply=True)
        with patch('server.instruction_api.MAX_PRESETS', len(self.library()['items'])):
            stale = self.request(source, persona='이전 변경 창의 문장')
            updated = self.edit(self.request(source, use_memory=True))
        latest = self.library()
        self.assertEqual(latest['profile']['version'], stale['expected_version'])
        self.assertIn(self.client.post(EDIT, json=stale).status_code, (404, 409))
        self.assertEqual(self.library(), latest)
        self.assertEqual(self.index_rows(source), [])
        self.assertTrue(self.index_rows(updated))
        self.index.assert_awaited_once()

    def test_stale_version_and_duplicate_profile_do_not_detach_files(self):
        source = self.save(fixture.WITH_DOCS, apply=True)
        duplicate = self.save(dict(PRESET, persona='별도 항목'))
        before = self.library()
        original = self.index_rows(source)
        self.index.reset_mock()
        requests = [
            self.request(source, expected_version='a' * 64, document_source_id=None, documents=[PDF]),
            self.request(source, title='다른 제목', persona=duplicate['persona']),
        ]
        for payload in requests:
            result = self.client.post(EDIT, json=payload)
            self.assertEqual(result.status_code, 409, result.text)
            self.assertEqual(self.library(), before)
            self.assertEqual(self.index_rows(source), original)
        self.index.assert_not_awaited()

    def test_other_accounts_cannot_supply_instruction_or_document_ids(self):
        auth = {'X-API-Key': 'v-fixture'}
        foreign = self.client.post(fixture.OTHER, headers=auth, json=fixture.WITH_DOCS).json()
        source = self.save(PRESET, apply=True)
        before = self.library()
        self.index.reset_mock()
        payload = self.request(source, persona='수정')
        self.assertEqual(self.client.post(fixture.OTHER + '/edit', json=payload).status_code, 401)
        for field in ('source_id', 'document_source_id'):
            for uid in (foreign['id'], str(uuid4())):
                r = self.client.post(EDIT, json={**payload, field: uid})
                self.assertEqual(r.status_code, 404, r.text)
                self.assertNotIn(foreign['title'], r.text)
        self.assertEqual(self.library(), before)
        self.assertEqual(self.client.get(fixture.OTHER, headers=auth).json()['items'], [foreign])
        self.index.assert_not_awaited()


class InstructionEditTests(EditScenario, unittest.TestCase):
    # Reuse the SQLite transaction/rollback shim without rerunning unrelated preset tests.
    setUp = fixture.InstructionTests.setUp
    connection = fixture.InstructionTests.connection
    execute = fixture.InstructionTests.execute

    def test_strict_request_shape_and_errors_do_not_echo_the_input(self):
        body = self.request(persona='private-marker')
        before = self.library()
        invalid = [{k: v for k, v in body.items() if k != missing} for missing in body]
        invalid += [dict(body, **change) for change in (
            dict(source_id='bad-id'), dict(document_source_id=1), dict(expected_version='x' * 64),
            dict(use_memory=True), dict(use_memory='false'), dict(use_memory=0), dict(use_memory=None),
            dict(documents=[]), dict(documents=None), dict(documents=[PDF, PDF]),
            dict(documents=[PDF], document_source_id=str(uuid4())),
            dict(documents=[dict(PDF, name='../private.pdf')]), dict(documents=[dict(PDF, data='bad')]),
            dict(title=' '), dict(robot_name='x' * 81), dict(user_name=''), dict(persona='x' * 2001),
            dict(additional='forged'), dict(purpose='forged'), dict(user_id='v'),
        )]
        for payload in invalid:
            response = self.client.post(EDIT, json=payload)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertNotIn('private-marker', response.text)
            self.assertNotIn(PDF['data'], response.text)
        duplicate = '{"source_id":null,' + json.dumps(body)[1:]
        self.assertEqual(self.client.post(EDIT, content=duplicate).status_code, 422)
        huge = {'Content-Length': str(fixture.MAX_UPLOAD_BYTES + 1)}
        self.assertEqual(self.client.post(EDIT, json=body, headers=huge).status_code, 413)
        large = ' ' * fixture.MAX_BODY_BYTES + json.dumps(body)
        self.assertEqual(self.client.post(EDIT, content=large).status_code, 413)
        self.assertEqual(self.library(), before)
        self.index.assert_not_awaited()

    def test_failed_index_and_late_database_error_preserve_previous_scope(self):
        source = self.save(fixture.WITH_DOCS, apply=True)
        before, rows = self.library(), self.index_rows(source)
        body = self.request(source, persona='다른 질문', documents=[dict(PDF, name='신규.pdf')],
                            document_source_id=None)
        self.index.side_effect = HTTPException(422, 'Cannot index')
        self.assertEqual(self.client.post(EDIT, json=body).status_code, 422)
        self.index.side_effect = None
        self.index.return_value = []
        self.assertEqual(self.client.post(EDIT, json=body).status_code, 502)
        self.fail = True
        self.assertEqual(self.client.post(EDIT, json=self.request(source, persona='바뀜')).status_code, 500)
        self.assertEqual(self.library(), before)
        self.assertEqual(self.index_rows(source), rows)

    def test_profile_version_rechecked_after_unlocked_indexing(self):
        source = self.save(fixture.WITH_DOCS, apply=True)
        before, rows = self.library(), self.index_rows(source)
        body = self.request(source, persona='덮어쓰지 않음', document_source_id=None,
                            documents=[dict(PDF, name='다른 자료.pdf')])

        async def concurrent_profile_change(documents):
            self.assertFalse(self.lock.locked())
            update = dict(user_name='다른 기기', robot_name='새 이름', persona='다른 내용',
                          expected_version=before['profile']['version'])
            self.assertEqual(self.client.patch(fixture.PROFILE, json=update).status_code, 200)
            return await fixture.fake_index(documents)

        self.index.side_effect = concurrent_profile_change
        self.assertEqual(self.client.post(EDIT, json=body).status_code, 409)
        final = self.library()
        self.assertEqual(final['profile']['robot_name'], '새 이름')
        self.assertEqual(final['items'], before['items'])
        self.assertEqual(self.index_rows(source), rows)

    def test_rename_hook_runs_once_only_after_successful_change(self):
        source = self.save(PRESET, apply=True)
        hook = AsyncMock()
        app = FastAPI()
        app.include_router(create_router(self.connection, fixture.authenticate, self.generate, self.index,
                                         on_rename=hook))
        with TestClient(app, headers={'X-API-Key': 'u-fixture'}) as client:
            stale = self.request(source, expected_version='0' * 64, robot_name='무효')
            self.assertEqual(client.post(EDIT, json=stale).status_code, 409)
            hook.assert_not_awaited()
            valid = self.request(source, robot_name='형주')
            self.assertEqual(client.post(EDIT, json=valid).status_code, 200)
            hook.assert_awaited_once_with('u')


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table PostgreSQL test')
class PgInstructionEditTests(EditScenario, unittest.TestCase):
    setUp = fixture.PgInstructionTests.setUp
