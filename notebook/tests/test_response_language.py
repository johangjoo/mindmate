"""Loopback desk and account API with synthetic identities, no network or audio."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from pc_test_app.backend import Desk
from pc_test_app.response_language import (LANGUAGES, LanguageClient, LanguageError,
                                          LanguageSettings)
from pc_test_app.server import create_app
from test_conversation_voice_backend import synthetic_config


class Account:
    def __init__(self):
        self.language, self.version = 'ko', 0
        self.requests = []
        self.offline = self.lost_ack = False

    def update(self, language):
        self.language = language
        self.version += 1

    def __call__(self, req):
        self.requests.append(req)
        if self.offline:
            return httpx.Response(404)
        if req.method == 'PUT':
            data = json.loads(req.content)
            if data['expected_version'] != self.version:
                return httpx.Response(409)
            self.update(data['response_language'])
            if self.lost_ack:
                raise httpx.ReadTimeout('synthetic')
        return httpx.Response(200, json=dict(response_language=self.language, version=self.version))

    @property
    def writes(self):
        return [r for r in self.requests if r.method == 'PUT']


def client(handler):
    return LanguageClient(synthetic_config(), transport=httpx.MockTransport(handler))


class LanguageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = Account()
        self.settings = LanguageSettings(client(self.api))

    async def test_endpoint_auth_all_codes_and_same_language_increment(self):
        cfg = synthetic_config()
        cfg.memory_user_id = 'synthetic/id'
        transport = LanguageClient(cfg, transport=httpx.MockTransport(self.api))
        self.assertEqual(await transport.read(), ('ko', 0))
        for v, code in enumerate(LANGUAGES):
            self.assertEqual(await transport.write(code, v), (code, v + 1))
            request = self.api.writes[-1]
            self.assertEqual(request.url.raw_path, b'/users/synthetic%2Fid/response-language')
            self.assertEqual(request.headers['x-api-key'], cfg.memory_api_key)
            self.assertEqual(json.loads(request.content), dict(response_language=code, expected_version=v))

    async def test_no_insecure_or_redirected_auth(self):
        for url in ('http://relay.invalid', 'https://name@relay.invalid', 'https://relay.invalid/#test',
                    'https://relay.invalid/?a=b', 'https://relay.invalid\\wrong'):
            config = synthetic_config()
            config.memory_server_url = url
            with self.assertRaises(ValueError):
                LanguageClient(config)
        handler = Mock(return_value=httpx.Response(307, headers={'location':'https://other.invalid/'}))
        with self.assertRaises(LanguageError):
            await client(handler).read()
        self.assertEqual(handler.call_count, 1)

    async def test_malformed_stale_or_mismatched_reply_not_accepted(self):
        for raw in (b'{}', b'abc', b' ' * 4097, b'{"response_language":"en","version":false}',
                    b'{"response_language":"de","version":1}', b'{"response_language":"ko","version":-1}',
                    b'{"response_language":"ko","version":1,"version":2}'):
            with self.assertRaises(LanguageError):
                await client(lambda _: httpx.Response(200, content=raw)).read()
        for code, version in [('ja', 1), ('en', 0)]:
            with self.assertRaises(LanguageError):
                await client(lambda _: httpx.Response(200, json=dict(response_language=code, version=version))).write('en', 0)
        self.api.update('en')
        await self.settings.refresh()
        self.api.version = 0
        await self.settings.refresh()
        self.assertFalse(self.settings.available)
        self.assertEqual(self.settings.version, 1)

    async def test_legacy_server_korean_and_session_only_without_put(self):
        self.api.offline = True
        s = await self.settings.begin('realtime')
        self.assertEqual(s.language, 'ko')
        self.assertFalse(self.settings.available)
        self.assertFalse((await s.request('en','persistent'))['ok'])
        self.assertTrue((await s.request('ja','session'))['ok'])
        self.assertEqual((s.language, s.desired), ('ko','ja'))
        self.assertFalse(self.api.writes)

    async def test_persistent_commits_before_ack_then_external_sync(self):
        s = await self.settings.begin('realtime')
        self.assertTrue((await s.request('ja','persistent'))['ok'])
        self.assertEqual((self.api.language, s.language, s.desired), ('ja','ko','ja'))
        self.assertTrue(self.settings.snapshot()['pending'])
        s.changed.clear()
        self.api.update('en')
        await self.settings.refresh()
        s.confirm('ja')
        self.assertTrue(s.changed.is_set())
        self.assertEqual((s.language,s.desired), ('ja','en'))
        s.confirm('en')
        self.assertFalse(self.settings.snapshot()['pending'])
        self.assertEqual(len(self.api.writes), 1)

    async def test_session_only_survives_poll_and_does_not_leak_to_next_session(self):
        s = await self.settings.begin('realtime')
        await s.request('zh', 'session')
        s.confirm('zh')
        await self.settings.refresh()
        self.assertEqual((s.desired,self.api.language), ('zh','ko'))
        self.settings.end()
        other = await self.settings.begin('realtime')
        self.assertEqual(other.language, 'ko')
        self.assertEqual((await s.request('ja','persistent'))['error'], 'ended')
        self.assertFalse(self.api.writes)

    async def test_next_session_keeps_this_conversation_even_after_reconnect(self):
        s = await self.settings.begin('realtime')
        for lost in (False,True):
            self.api.lost_ack = lost
            reply = await s.request('en','next_session')
            self.assertEqual(reply['ok'], not lost)
            self.api.offline = True
            await self.settings.refresh()
            self.api.offline = False
            await self.settings.refresh()
            self.assertEqual((s.language,s.desired), ('ko','ko'))
            self.assertFalse(s.changed.is_set())
        self.assertEqual(len(self.api.writes), 2)
        self.settings.end()
        self.assertEqual((await self.settings.begin('live')).language, 'en')

    async def test_live_frozen_until_restart(self):
        live = await self.settings.begin('live')
        await self.settings.save('auto',0)
        self.assertEqual((live.language,live.desired), ('ko','ko'))
        self.assertFalse(self.settings.snapshot()['pending'])
        self.assertEqual((await self.settings.begin('live')).language,'auto')

    async def test_failed_second_deferral_never_releases_first_or_hides_another_device(self):
        s = await self.settings.begin('realtime')
        await s.request('en','next_session')
        self.api.offline = True
        self.assertFalse((await s.request('ja','next_session'))['ok'])
        self.api.offline = False
        await self.settings.refresh()
        self.assertEqual((s.language,s.desired), ('ko','ko'))
        self.api.update('zh')
        await self.settings.refresh()
        self.assertEqual(s.desired,'zh')
        self.assertEqual(len(self.api.writes),2)

    async def test_invalid_tool_arguments_never_write(self):
        s = await self.settings.begin('realtime')
        for args in [('jp','persistent'),('ko',None),('ja','once'),(True,'persistent'),('en',{})]:
            self.assertEqual((await s.request(*args))['error'],'invalid')
        self.assertFalse(self.api.writes)

    async def test_concurrent_clients_and_conflict_readback(self):
        s = await self.settings.begin('realtime')
        self.api.update('zh')
        self.assertEqual((await s.request('en','persistent'))['error'],'conflict')
        self.assertEqual(self.settings.version,1)
        self.assertEqual(s.desired,'zh')
        self.assertEqual(len(self.api.writes),1)
        results = await asyncio.gather(self.settings.save('en',1),self.settings.save('ja',1),
                                       return_exceptions=True)
        self.assertEqual(sum(isinstance(x,LanguageError) for x in results),1)
        self.assertEqual(len(self.api.writes),2)

    async def test_poll_get_only_and_cancellation(self):
        s = await self.settings.begin('realtime')
        poll = asyncio.create_task(self.settings.poll(lambda: False, interval=.01))
        try:
            self.api.update('en')
            await asyncio.wait_for(s.changed.wait(),1)
            self.assertEqual(s.desired,'en')
            self.assertEqual(self.api.writes,[])
        finally:
            poll.cancel()
            await asyncio.gather(poll, return_exceptions=True)

    async def test_local_route_origin_validation_and_conflict(self):
        desk = Desk()
        self.addAsyncCleanup(desk.close)
        desk.languages = self.settings
        await desk.languages.refresh()
        origin = 'http://127.0.0.1:18768'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(desk,configure=False)),
                                     base_url=origin) as local:
            url='/api/response-language'
            data=dict(response_language='en',expected_version=0)
            self.assertEqual((await local.post(url,json=data)).status_code,403)
            local.headers['origin']=origin
            bad = b'{"response_language":"ko","expected_version":0,"expected_version":0}'
            for raw, status in [(bad,400),(b' '*1025,413)]:
                reply = await local.post(url, content=raw, headers={'content-type':'application/json'})
                self.assertEqual(reply.status_code,status)
            for invalid in (dict(data,expected_version=False),dict(data,response_language='jp'),dict(data,user_id='fake')):
                self.assertEqual((await local.post(url,json=invalid)).status_code,400)
            self.assertEqual((await local.post(url,json=data)).status_code,200)
            self.api.update('ja')
            result=await local.post(url,json=dict(data,expected_version=1))
            self.assertEqual(result.status_code,409)
            state=(await local.get('/api/state')).json()['response_language']
            self.assertEqual((state['language'],state['version'],state['error']),('ja',2,'conflict'))
            self.assertNotIn('synthetic',str(state))
            self.assertEqual(len(self.api.writes),2)

    async def test_real_desk_routes_with_fake_transport_and_audio(self):
        from session_prompt import response_language_instruction
        desk = Desk()
        self.addAsyncCleanup(desk.close)
        desk.languages = self.settings
        desk._config = synthetic_config()
        desk.session_started = time.monotonic()
        desk.memory = Mock(return_value=SimpleNamespace(verify=AsyncMock(return_value=True),
            get_memory_pack=AsyncMock(return_value={'text':'Synthetic context'})))
        self.enterContext(patch('pc_test_app.backend.ObservedAudio'))
        self.enterContext(patch('tools.set_memory_server_config'))
        self.enterContext(patch('tools.set_default_location'))
        rt = self.enterContext(patch('console_session.run_console_session', new=AsyncMock(return_value=('sleep',[],None,None))))
        live = self.enterContext(patch('live_session.run_live_session', new=AsyncMock(return_value=('sleep',[],None,None))))
        self.api.update('ja')
        desk.session_voice_profile = Mock(return_value=dict(kind='builtin',builtin_voice='marin'))
        await desk._real_session()
        options = rt.call_args.args[0]._options
        self.assertEqual(options.response_language,'ja')
        self.assertFalse(options.language or options.transcription_prompt)
        self.assertIn(response_language_instruction('ja'),options.instructions)
        self.assertIs(rt.call_args.kwargs['response_language'],desk.languages.current)
        self.api.update('zh')
        desk.conversation_mode = 'live'
        await desk._real_session()
        options = live.call_args.args[0]._options
        for prompt in (options.instructions,options.backend_instructions):
            self.assertIn(response_language_instruction('zh',language_tool=False),prompt)
            self.assertNotIn('set_response_language',prompt)
        self.assertFalse(self.api.writes)
