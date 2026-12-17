import asyncio
import io
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import httpx

from pc_test_app.backend import Desk, ObservedTTS
from pc_test_app.server import create_app
from pc_test_app.voice_library import VoiceLibraryClient, VoiceLibraryError, MAX_AUDIO_BYTES
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError


VID='a'*32
CONFIG=SimpleNamespace(memory_server_url='https://api.example.test',memory_user_id='account a',memory_api_key='test-only-key')
CHOICE=dict(voice_id=VID,revision=1,tts_model='qwen-0.6b')

def voice(**changes):
    return dict(dict(voice_id=VID,name='Test',status='ready',transcript='test words',revision=1,
                duration_s=4.0,created_at='2026-11-29T00:00:00Z',updated_at='2026-11-29T00:00:00Z',error=None),**changes)

def listing(chosen=None, rows=None):
    return dict(voices=[voice()] if rows is None else rows,selection=chosen,
                limits={'max_upload_bytes':MAX_AUDIO_BYTES,'min_seconds':3,'max_seconds':30},
                supported_models=['qwen-0.6b','qwen-1.7b'])

class LibraryClientTests(IsolatedAsyncioTestCase):
    async def test_detected_language_optional_nullable_and_original_japanese_transcript_preserved(self):
        original='  こんにちは。\n今日は音声登録の確認です。  '
        for metadata in ({},{'detected_language':None},{'detected_language':'ja'},
                         {'detected_language':'ko'},{'detected_language':'en'},{'detected_language':'cy'}):
            payload=voice(transcript=original,**metadata)
            client=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(lambda req:httpx.Response(200,json=payload)))
            result=await client.get(VID)
            self.assertEqual(result['transcript'],original)
            self.assertEqual('detected_language' in result,'detected_language' in metadata)
            if metadata:self.assertEqual(result['detected_language'],metadata['detected_language'])
            self.assertEqual(payload,voice(transcript=original,**metadata))

    async def test_detected_language_rejects_malformed_values_instead_of_claiming_korean(self):
        for value in ('','JA','japanese','ja-JP','ja\n','<script>',42,True,[],{}):
            payload=voice(detected_language=value)
            client=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(lambda req:httpx.Response(200,json=listing(rows=[payload]))))
            with self.assertRaises(VoiceLibraryError):await client.list()

    async def test_account_path_auth_and_upload_bytes_preserved_without_redirects(self):
        seen=[]
        def handler(request):
            seen.append(request)
            return httpx.Response(202,json=voice())
        client=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(handler))
        audio=b'fake-wav-not-a-recording'
        await client.upload(' named ',audio,'audio/wav')
        req=seen[0]
        self.assertEqual(req.url.raw_path,b'/users/account%20a/voices?name=named')
        self.assertEqual(req.headers['X-API-Key'],'test-only-key')
        self.assertEqual(req.content,audio)
        redirects=[]
        def redirect(request):
            redirects.append(request)
            return httpx.Response(307,headers={'Location':'https://other.example.test'},content=b'private-error')
        with self.assertRaises(VoiceLibraryError) as caught:
            await VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(redirect)).list()
        self.assertEqual(len(redirects),1)
        self.assertNotIn('private-error',str(caught.exception))

    async def test_response_bound_and_selection_must_be_explicit_and_match_ready_revision(self):
        bad=[listing(CHOICE,[]),dict(listing(),selection=dict(CHOICE,revision=2))]
        missing=listing();del missing['selection'];bad.append(missing)
        for payload in bad:
            client=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(lambda req:httpx.Response(200,json=payload)))
            with self.assertRaises(VoiceLibraryError):await client.list()
        client=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(lambda req:httpx.Response(200,content=b'x'*(256*1024+1))))
        with self.assertRaises(VoiceLibraryError):await client.list()

    async def test_all_crud_response_contracts_and_transcript_limit(self):
        seen=[]
        def handler(req):
            seen.append(req)
            if req.method=='PUT':return httpx.Response(200,json={'selection':CHOICE})
            if req.method=='DELETE':return httpx.Response(200,json={'deleted':True,'selection':None})
            if req.url.path.endswith('/voices'):return httpx.Response(200,json=listing())
            return httpx.Response(200,json=voice())
        client=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(handler))
        await client.list();await client.get(VID);await client.transcript(VID,'x'*2000)
        self.assertEqual((await client.select(CHOICE))['selection'],CHOICE)
        self.assertTrue((await client.delete(VID))['deleted'])
        self.assertEqual(json.loads(seen[2].content)['transcript'],'x'*2000)
        for text in ('', 'x'*2001):
            with self.assertRaises(VoiceLibraryError):await client.transcript(VID,text)
        with self.assertRaises(VoiceLibraryError):await client.upload('x',b'x'*(MAX_AUDIO_BYTES+1),'audio/wav')
        self.assertEqual(len(seen),5)

    async def test_tls_credentials_and_user_path_validation(self):
        for url in ('http://api.example.test','https://user:secret@api.example.test','https://api.example.test?key=secret'):
            with self.assertRaises(VoiceLibraryError):VoiceLibraryClient(SimpleNamespace(**dict(vars(CONFIG),memory_server_url=url)))

class VoiceProxyTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.seen=[]
        def handler(req):
            self.seen.append(req)
            if req.method=='PUT':return httpx.Response(200,json={'selection':json.loads(req.content) if json.loads(req.content)['voice_id'] else None})
            if req.method=='DELETE':return httpx.Response(200,json={'deleted':True,'selection':None})
            return httpx.Response(200,json=listing() if req.url.path.endswith('/voices') and req.method=='GET' else voice())
        self.desk=Desk()
        self.desk.voice_library=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(handler))
        self.desk.voice_sync='unknown'
        self.http=httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.desk,configure=False)),base_url='http://127.0.0.1:18768')
        self.origin={'Origin':'http://127.0.0.1:18768'}

    async def asyncTearDown(self):
        await self.http.aclose();await self.desk.close()

    async def test_proxy_origin_size_and_csp(self):
        result=await self.http.get('/api/voices')
        self.assertEqual(result.status_code,200)
        self.assertNotIn('test-only-key',result.text)
        self.assertIn("media-src 'self' blob:",result.headers['content-security-policy'])
        for headers in ({},{'Origin':'http://evil.example.test'}):
            r=await self.http.put('/api/voices/selection',json=CHOICE,headers=headers)
            self.assertEqual(r.status_code,403)
        r=await self.http.post('/api/voices?name=test',content=b'x',headers=dict(self.origin,**{'Content-Type':'audio/wav','Content-Length':str(MAX_AUDIO_BYTES+1)}))
        self.assertEqual(r.status_code,413)
        self.assertEqual(len(self.seen),1)

    async def test_selection_restores_output_default_and_denies_changes_during_conversation(self):
        self.desk.output='realtime_audio'
        self.desk.voice_settings.save('cosyvoice')
        # T119 requires an explicit kind choice; selection never changes a different mode.
        self.desk.diagnostic=True
        await self.desk.command({'type':'conversation_voice','mode':'realtime','kind':'cloned_tts'})
        r=await self.http.put('/api/voices/selection',json=CHOICE,headers=self.origin)
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.desk.output,'cosyvoice_tts')
        self.assertEqual(self.desk.tts_options(),dict(tts_model='qwen-0.6b',custom_voice_id=VID,custom_voice_revision=1))
        self.desk.session_task=asyncio.create_task(asyncio.Event().wait())
        try:
            r=await self.http.delete('/api/voices/'+VID,headers=self.origin)
            self.assertEqual(r.status_code,409)
            self.assertEqual(len(self.seen),1)
        finally:
            self.desk.session_task.cancel();await asyncio.gather(self.desk.session_task,return_exceptions=True)
        r=await self.http.put('/api/voices/selection',json={'voice_id':None},headers=self.origin)
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.desk.effective_tts_model,'qwen-0.6b')
        self.assertTrue(all(request.method == 'GET' for request in self.seen))

    async def test_sync_failure_never_turns_selected_voice_into_default(self):
        self.desk.voice_selection=dict(CHOICE)
        self.desk.voice_library=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(lambda req:httpx.Response(503,content=b'private details')))
        await self.desk.restore_voice_library()
        self.assertEqual(self.desk.voice_selection,CHOICE)
        self.assertEqual(self.desk.voice_sync,'error')
        with self.assertRaises(ValueError):self.desk.tts_options()
        self.assertNotIn('private',str(list(self.desk.logs)))

    async def test_immutable_selected_revision_survives_edit_refresh_and_restart_until_explicit_selection(self):
        saved=dict(CHOICE)
        latest=voice()
        def handler(req):
            nonlocal saved,latest
            if req.method=='PATCH':
                latest=voice(revision=2,transcript='updated words')
                return httpx.Response(200,json=latest)
            if req.method=='PUT':
                saved=json.loads(req.content)
                return httpx.Response(200,json={'selection':saved})
            return httpx.Response(200,json=listing(saved,[latest]))
        self.desk.voice_library=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(handler))
        await self.desk.restore_voice_library()
        await self.desk.voice_request('transcript',VID,'updated words')
        await self.desk.voice_request('list')
        self.assertEqual(self.desk.voice_sync,'ready')
        self.assertEqual(self.desk.tts_options()['custom_voice_revision'],1)
        restarted=Desk()
        restarted.voice_library=VoiceLibraryClient(CONFIG,transport=httpx.MockTransport(handler))
        await restarted.restore_voice_library(restore_output=True)
        self.assertEqual(restarted.tts_options()['custom_voice_revision'],1)
        await restarted.voice_request('select',dict(CHOICE,revision=2))
        self.assertEqual(restarted.tts_options()['custom_voice_revision'],2)
        await restarted.close()

class PCMResponse(io.BytesIO):
    def __init__(self,headers,data=b'pcm'):
        super().__init__(data);self.headers=headers

class CustomVoiceTTSTests(IsolatedAsyncioTestCase):
    def client(self,**kwargs):
        return CosyVoiceTTSClient('https://api.example.test/tts',tts_model='qwen-0.6b',custom_voice_id=VID,custom_voice_revision=1,**kwargs)

    async def test_payload_health_query_and_voice_headers_before_pcm(self):
        seen=[]
        def opener(req,**kwargs):
            seen.append(req)
            if '/health?' in req.full_url:return PCMResponse({},b'{"status":"ready"}')
            return PCMResponse({'X-TTS-Model':'qwen-0.6b','X-Sample-Rate':'24000','X-Voice-ID':VID,'X-Voice-Revision':'1'})
        with patch('tts_client.urlopen',opener):
            self.assertEqual([c async for c in self.client().stream_pcm('private words')],[b'pcm'])
            await self.client().verify()
        payload=json.loads(seen[0].data)
        self.assertEqual((payload['custom_voice_id'],payload['custom_voice_revision']),(VID,1))
        self.assertIn('custom_voice_id='+VID,seen[1].full_url)
        self.assertIn('tts_model=qwen-0.6b',seen[1].full_url)
        for identifier,revision in ((None,None),('b'*32,'1'),(VID,'2')):
            response=PCMResponse({'X-TTS-Model':'qwen-0.6b','X-Sample-Rate':'24000','X-Voice-ID':identifier,'X-Voice-Revision':revision})
            with patch('tts_client.urlopen',return_value=response):
                with self.assertRaises(TTSModelMismatchError):_=[c async for c in self.client().stream_pcm('private')]
            self.assertTrue(response.closed)

    async def test_snapshot_pins_model_voice_and_revision_for_all_chunks(self):
        desk=Desk();desk.voice_selection=dict(CHOICE);desk.voice_sync='ready'
        wrapper=ObservedTTS(CosyVoiceTTSClient('https://api.example.test/tts'),desk)
        first=wrapper.for_utterance()
        desk.voice_selection=dict(CHOICE,tts_model='qwen-1.7b',revision=2)
        second=wrapper.for_utterance()
        self.assertEqual((first.inner.tts_model,first.inner.custom_voice_id,first.inner.custom_voice_revision),('qwen-0.6b',VID,1))
        self.assertEqual((second.inner.tts_model,second.inner.custom_voice_id,second.inner.custom_voice_revision),('qwen-1.7b',VID,2))

    async def test_invalid_pair_and_upstream_error_do_not_expose_reference_text(self):
        for values in ({'custom_voice_id':VID},{'custom_voice_revision':1},
                       {'custom_voice_id':VID,'custom_voice_revision':True},
                       {'custom_voice_id':VID,'custom_voice_revision':1,'tts_model':'cosyvoice'}):
            with self.assertRaises(ValueError):CosyVoiceTTSClient('https://api.example.test',**values)
        failure=HTTPError('https://api.example.test',422,'failure',{},io.BytesIO(b'private transcript'))
        with patch('tts_client.urlopen',side_effect=failure):
            with self.assertRaises(RuntimeError) as caught:_=[c async for c in self.client().stream_pcm('private')]
        self.assertNotIn('private',str(caught.exception))
