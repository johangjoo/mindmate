"""Local browser API boundaries with synthetic upstream records, no network."""
import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pc_test_app.backend import Desk
from pc_test_app.server import create_app
from pc_test_app.prompt_voices import PromptVoiceClient
from tests.test_conversation_voice_backend import (REQUEST_ID, VOICE_ID, CLONE_A,
                                                   prompt_record, clone_listing, synthetic_config)


class ConversationVoiceRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.desk = Desk(session_runner=AsyncMock())
        self.desk.diagnostic = True
        self.desk.ensure_voice_preferences()
        self.desk.voice_library = Mock(list=AsyncMock(return_value=clone_listing()),
                                       select=AsyncMock())
        self.desk.prompt_voice_client = Mock(
            create=AsyncMock(return_value=prompt_record('creating')),
            get_request=AsyncMock(return_value=prompt_record()),
            list=AsyncMock(return_value={'voices':[prompt_record()], 'requests':[], 'limits':{}}),
            delete=AsyncMock(return_value=prompt_record('deleted')))
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(
            app=create_app(self.desk, configure=False)), base_url='http://127.0.0.1:18768')
        self.origin = {'Origin': 'http://127.0.0.1:18768'}
        self.addAsyncCleanup(self.desk.close)
        self.addAsyncCleanup(self.http.aclose)

    async def prompt_mode(self):
        await self.desk.command({'type':'conversation_mode','mode':'live'})
        await self.desk.command({'type':'conversation_voice','mode':'live','kind':'prompt'})

    async def test_prompt_origin_and_mode_gate_before_upstream(self):
        request = dict(request_id=REQUEST_ID, name='Synthetic voice', prompt='Synthetic test voice.')
        result = await self.http.post('/api/live/voices', json=request)
        self.assertEqual(result.status_code, 403)
        result = await self.http.post('/api/live/voices', json=request, headers=self.origin)
        self.assertEqual(result.status_code, 409)
        self.desk.prompt_voice_client.create.assert_not_awaited()

    async def test_explicit_create_then_same_uuid_poll_then_delete_routes(self):
        await self.prompt_mode()
        request = dict(request_id=REQUEST_ID, name='Synthetic voice', prompt='Synthetic test voice.')
        result = await self.http.post('/api/live/voices', json=request, headers=self.origin)
        self.assertEqual(result.status_code, 202)
        self.assertTrue(self.desk.prompt_voice_busy)
        result = await self.http.get('/api/live/voices/requests/' + REQUEST_ID)
        self.assertEqual((result.status_code, result.json()['status']), (200, 'ready'))
        result = await self.http.delete('/api/live/voices/' + VOICE_ID, headers=self.origin)
        self.assertEqual((result.status_code, result.json()['status']), (200, 'deleted'))
        self.desk.prompt_voice_client.create.assert_awaited_once_with(request)
        self.desk.prompt_voice_client.get_request.assert_awaited_once_with(REQUEST_ID)

    async def test_stale_model_query_cannot_change_current_model_selection(self):
        result = await self.http.put('/api/voices/selection?mode=live', json=CLONE_A, headers=self.origin)
        self.assertEqual(result.status_code, 409)
        self.desk.voice_library.list.assert_not_awaited()
        result = await self.http.put('/api/voices/selection?mode=realtime', json=CLONE_A, headers=self.origin)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.desk.voice_profile('realtime')['selection'], CLONE_A)
        self.assertIsNone(self.desk.voice_profile('live')['selection'])
        self.desk.voice_library.select.assert_not_awaited()

    async def test_pending_start_and_active_session_reject_prompt_writes(self):
        await self.prompt_mode()
        request = dict(request_id=REQUEST_ID, name='Synthetic voice', prompt='Synthetic test voice.')
        self.desk._manual_start_requests = 1
        result = await self.http.post('/api/live/voices', json=request, headers=self.origin)
        self.assertEqual(result.status_code, 409)
        self.desk._manual_start_requests = 0
        self.desk.session_task = asyncio.create_task(asyncio.Event().wait())
        result = await self.http.delete('/api/live/voices/' + VOICE_ID, headers=self.origin)
        self.assertEqual(result.status_code, 409)
        self.desk.prompt_voice_client.create.assert_not_awaited()
        self.desk.prompt_voice_client.delete.assert_not_awaited()

    async def test_bad_json_and_oversize_create_never_reaches_provider(self):
        await self.prompt_mode()
        for content, expected in ((b'[]',400), (b'{bad',400), (b'x' * 16385,413)):
            result = await self.http.post('/api/live/voices', content=content,
                headers={**self.origin, 'Content-Type':'application/json'})
            self.assertEqual(result.status_code, expected)
        self.desk.prompt_voice_client.create.assert_not_awaited()

    async def test_local_validation_marks_only_fresh_uuid_definitely_not_submitted(self):
        await self.prompt_mode()
        request = dict(request_id=REQUEST_ID, name='', prompt='Synthetic test voice.')
        result = await self.http.post('/api/live/voices', json=request, headers=self.origin)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()['creation_outcome'], 'not_submitted')
        self.assertEqual(result.json()['request_id'], REQUEST_ID)
        self.desk.prompt_voice_client.create.assert_not_awaited()
        self.desk.prompt_voice_journal.before_create({**request, 'name':'Earlier request'})
        result = await self.http.post('/api/live/voices', json=request, headers=self.origin)
        self.assertNotIn('creation_outcome', result.json())
        self.assertEqual(len(self.desk.prompt_voice_journal.unresolved()), 1)

    async def test_exact_upstream_rejection_flows_to_ui_marker_only_on_first_post(self):
        await self.prompt_mode()
        seen = []
        def reject(request):
            seen.append(request)
            return httpx.Response(409,json={'detail':'live_voice_limit_reached'})
        self.desk.prompt_voice_client = PromptVoiceClient(synthetic_config(),
            transport=httpx.MockTransport(reject))
        request = dict(request_id=REQUEST_ID,name='Synthetic voice',prompt='Synthetic test voice.')
        result = await self.http.post('/api/live/voices',json=request,headers=self.origin)
        self.assertEqual(result.status_code,409)
        self.assertEqual(result.json(),dict(error='prompt_voice_conflict',
            creation_outcome='not_submitted',request_id=REQUEST_ID))
        self.assertEqual(self.desk.prompt_voice_journal.unresolved(),[])
        self.desk.prompt_voice_journal.before_create(request)
        result = await self.http.post('/api/live/voices',json=request,headers=self.origin)
        self.assertEqual(result.status_code,409)
        self.assertNotIn('creation_outcome',result.json())
        self.assertEqual(len(self.desk.prompt_voice_journal.unresolved()),1)
        self.assertEqual([r.method for r in seen],['POST','POST'])


if __name__ == '__main__':
    unittest.main()
