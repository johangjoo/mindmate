import asyncio
import json
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from server.inference_api import create_router
from server.voice_profiles import VoiceProfileError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError


class PublicInferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        token = Path(self.temp.name)/'token'
        token.write_text('internal-secret-'*3)
        self.env = patch.dict(os.environ, {'MINDMATE_INFERENCE_USERS':'alice', 'MINDMATE_VLM_MODE':'local',
                          'MINDMATE_INTERNAL_VLM_TOKEN_FILE':str(token)})
        self.env.start()
        self.calls = []
        self.reference_calls = []
        self.fail = False
        async def backend(request):
            self.calls.append(request)
            if getattr(self, 'hold_synthesis', False):
                self.synthesis_started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    self.synthesis_cancelled = True
            if self.fail:
                return httpx.Response(500, text='secret backend traceback')
            if getattr(self, 'backend_status', 200) != 200:
                return httpx.Response(self.backend_status, text='private backend detail')
            if request.url.path == '/health':
                health = {'status':'ready','model_dir':'private-path','sample_rate':24000}
                if request.url.port == 18786:
                    health.update(model='qwen-1.7b', loaded_model=getattr(self, 'loaded_model', 'qwen-1.7b'),
                                  warmed=True)
                return httpx.Response(200, json=health)
            if request.url.path == '/v1/tts':
                headers = {'X-Sample-Rate':'24000'}
                if request.url.port == 18786:
                    body = json.loads(request.content)
                    headers['X-TTS-Model'] = getattr(self, 'reported_model', body['tts_model'])
                    engine = getattr(self, 'reported_engine', 'qwen-1.7b')
                    if engine is not None:
                        headers['X-TTS-Engine'] = engine
                    actual = getattr(self, 'reported_language', body.get('response_language', 'ko'))
                    if actual is not None:
                        headers['X-Response-Language'] = actual
                    if 'voice_reference' in body:
                        ref = body['voice_reference']
                        headers['X-Voice-ID'] = getattr(self, 'reported_voice', ref['voice_id'])
                        headers['X-Voice-Revision'] = str(getattr(self, 'reported_revision', ref['revision']))
                return httpx.Response(200, content=getattr(self, 'pcm', b'\x01\x00'*240), headers=headers)
            return httpx.Response(200, json={'request_id':json.loads(request.content)['request_id']})
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != 'key-'+user_id:
                raise HTTPException(401)
        app = FastAPI()
        def resolve_reference(user_id, voice_id, revision, *, current_only=False):
            self.reference_calls.append((user_id, voice_id, revision))
            if user_id != 'bob' or voice_id != 'b'*32 or revision not in (1, 2) or getattr(self,'deleted',False):
                raise VoiceProfileError(404, 'voice_not_found')
            if current_only and revision != getattr(self, 'current_revision', 2):
                raise VoiceProfileError(409, 'revision_conflict')
            return {'owner_key': hashlib.sha256(user_id.encode()).hexdigest(),
                    'voice_id': voice_id, 'revision': revision}
        app.include_router(create_router(auth, transport=httpx.MockTransport(backend),
                           voice_service=SimpleNamespace(resolve_reference=resolve_reference)))
        self.c = TestClient(app)
        self.base = '/users/alice/inference'
        self.headers = {'X-API-Key':'key-alice'}

    def tearDown(self):
        self.c.close()
        self.env.stop()
        self.temp.cleanup()

    def test_auth_before_gpu_and_personal_voice_access(self):
        self.assertEqual(self.c.get(self.base+'/tts/health').status_code,401)
        self.assertEqual(self.c.get('/users/bob/inference/tts/health',headers={'X-API-Key':'key-alice'}).status_code,401)
        self.assertEqual(self.c.get('/users/bob/inference/tts/health',headers={'X-API-Key':'key-bob'}).status_code,403)
        self.assertFalse(self.calls)

    def test_health_redacts_backend_paths(self):
        r=self.c.get(self.base+'/tts/health',headers=self.headers)
        self.assertEqual(r.status_code,200)
        self.assertNotIn('model_dir',r.json())

    def test_registered_voice_authorizes_own_reference_without_unlocking_private_default(self):
        headers = {'X-API-Key': 'key-bob'}
        path = '/users/bob/inference/tts/v1/tts'
        payload = {'text': '등록 음성 시험', 'tts_model': 'qwen-0.6b',
                   'custom_voice_id': 'b'*32, 'custom_voice_revision': 1}
        r = self.c.post(path, headers=headers, json=payload)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers['x-voice-id'], 'b'*32)
        self.assertEqual(r.headers['x-voice-revision'], '1')
        forwarded = json.loads(self.calls[-1].content)
        self.assertEqual(set(forwarded), {'text', 'character_id', 'tts_model', 'voice_reference'})
        self.assertEqual(forwarded['voice_reference']['owner_key'], hashlib.sha256(b'bob').hexdigest())
        self.assertNotIn('x-api-key', self.calls[-1].headers)
        self.assertEqual(self.c.post(path, headers=headers, json={'text': 'test'}).status_code, 403)
        self.assertEqual(self.c.post('/users/alice/inference/tts/v1/tts', headers=self.headers,
                                    json=payload).status_code, 404)
        self.assertEqual(len(self.calls), 1)

    def test_registered_voice_health_uses_same_ownership_and_qwen_backend(self):
        query = {'custom_voice_id': 'b'*32, 'custom_voice_revision': 2, 'tts_model': 'voxcpm2'}
        r = self.c.get('/users/bob/inference/tts/health', params=query, headers={'X-API-Key': 'key-bob'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.calls[-1].url.port, 18786)
        self.assertEqual(r.json()['loaded_model'], 'qwen-1.7b')
        self.assertNotIn('model_dir', r.json())
        self.assertEqual(self.c.get('/users/alice/inference/tts/health', params=query,
                                    headers=self.headers).status_code, 404)
        self.assertEqual(self.c.get('/users/bob/inference/vlm/health', params=query,
                                    headers={'X-API-Key': 'key-bob'}).status_code, 422)
        self.assertEqual(len(self.calls), 1)

    def test_registered_voice_partial_invalid_and_unauthorized_inputs_never_reach_backend(self):
        path = '/users/bob/inference/tts/v1/tts'
        good = {'text': 'test', 'tts_model': 'qwen-1.7b',
                'custom_voice_id': 'b'*32, 'custom_voice_revision': 1}
        self.assertEqual(self.c.post(path, json=good).status_code, 401)
        self.assertFalse(self.reference_calls)
        for changes in ({'custom_voice_id': None}, {'custom_voice_revision': None},
                        {'custom_voice_revision': True}, {'custom_voice_revision': 1.5},
                        {'tts_model': 'cosyvoice'}):
            self.assertEqual(self.c.post(path, headers={'X-API-Key': 'key-bob'},
                                        json=dict(good, **changes)).status_code, 422)
        for field in ('custom_voice_id', 'custom_voice_revision'):
            bad = dict(good)
            bad.pop(field)
            self.assertEqual(self.c.post(path, headers={'X-API-Key': 'key-bob'}, json=bad).status_code, 422)
        self.assertFalse(self.calls)

    def test_registered_voice_identity_mismatch_fails_without_fallback_and_releases_lock(self):
        path = '/users/bob/inference/tts/v1/tts'
        payload = {'text': 'test', 'tts_model': 'qwen-1.7b',
                   'custom_voice_id': 'b'*32, 'custom_voice_revision': 1}
        self.reported_voice = 'c'*32
        r = self.c.post(path, headers={'X-API-Key': 'key-bob'}, json=payload)
        self.assertEqual(r.status_code, 502)
        del self.reported_voice
        self.reported_revision = 2
        self.assertEqual(self.c.post(path, headers={'X-API-Key': 'key-bob'}, json=payload).status_code, 502)
        del self.reported_revision
        self.assertEqual(self.c.post(path, headers={'X-API-Key': 'key-bob'}, json=payload).status_code, 200)
        self.assertTrue(all(req.url.port == 18786 for req in self.calls))

    def test_deleted_registered_reference_status_is_preserved_without_private_details(self):
        payload = {'text': 'test', 'tts_model': 'qwen-1.7b',
                   'custom_voice_id': 'b'*32, 'custom_voice_revision': 1}
        for code in (404, 409):
            self.backend_status = code
            result = self.c.post('/users/bob/inference/tts/v1/tts',
                                 headers={'X-API-Key': 'key-bob'}, json=payload)
            self.assertEqual(result.status_code, code)
            self.assertNotIn('private backend detail', result.text)

    def test_pcm_stream_and_lock_released_for_next_request(self):
        for _ in range(2):
            r=self.c.post(self.base+'/tts/v1/tts',headers=self.headers,json={'text':'시험입니다.','character_id':'study'})
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.content,b'\x01\x00'*240)
            self.assertEqual(r.headers['x-sample-rate'],'24000')
        self.assertNotIn('x-api-key',self.calls[0].headers)

    def test_preview_is_fixed_registered_speech_in_a_mobile_wav(self):
        voice_id = 'b'*32
        path = f'/users/bob/inference/tts/voices/{voice_id}/preview'
        headers = {'X-API-Key':'key-bob'}
        created = self.c.post(path, params={'revision': 2}, headers=headers)
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.headers['cache-control'], 'private, no-store')
        details = created.json()
        self.assertEqual(set(details), {'handle','expires_at'})
        self.assertRegex(details['handle'], r'^[0-9a-f]{48}$')
        self.assertLess(abs(details['expires_at']/1000 - time.time()-120), 2)
        audio = '/users/bob/inference/tts/voices/previews/'+details['handle']
        r = self.c.get(audio, headers=headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers['content-type'], 'audio/wav')
        self.assertEqual(r.headers['cache-control'], 'private, no-store')
        self.assertEqual(r.headers['x-voice-id'], voice_id)
        self.assertEqual(r.headers['x-voice-revision'], '2')
        # Existing Android and web relays validate this legacy model ID.
        self.assertEqual(r.headers['x-tts-model'], 'qwen-1.7b')
        self.assertEqual(r.headers['x-tts-engine'], 'qwen-1.7b')
        with wave.open(io.BytesIO(r.content)) as frames:
            self.assertEqual((frames.getnchannels(), frames.getsampwidth(), frames.getframerate()), (1, 2, 24000))
            self.assertEqual(frames.readframes(frames.getnframes()), b'\x01\x00'*240)
        self.assertEqual(self.reference_calls, [('bob', voice_id, 2)]*2)
        self.assertEqual(self.c.get(audio, headers=headers).content,r.content)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0].url.port, 18786)
        self.assertEqual(json.loads(self.calls[0].content), {
            'text': '안녕하세요. 제 목소리를 들어 보세요.', 'tts_model': 'qwen-1.7b',
            'character_id':'study', 'voice_reference':{'owner_key':hashlib.sha256(b'bob').hexdigest(),
                                                       'voice_id':voice_id,'revision':2},
        })
        self.assertNotIn('X-API-Key', self.calls[0].headers)

    def test_private_handles_are_bound_to_account_session_and_current_voice_revision(self):
        post = '/users/bob/inference/tts/voices/'+'b'*32+'/preview?revision=2'
        play = '/users/bob/inference/tts/voices/previews/'
        headers = {'X-API-Key':'key-bob', 'X-Mindmate-Preview-Session':'a'*64}
        bad = {**headers, 'X-Mindmate-Preview-Session':'bad'}
        self.assertEqual(self.c.post(post,headers=bad).status_code,422)
        def issued():
            response = self.c.post(post, headers=headers)
            self.assertEqual(response.status_code,200)
            return play+response.json()['handle']
        url = issued()
        self.assertEqual(self.c.get(url).status_code,401)
        self.assertEqual(self.c.get(url,headers={'X-API-Key':'key-bob'}).status_code,404)
        self.assertEqual(self.c.get(url,headers={**headers,'X-Mindmate-Preview-Session':'b'*64}).status_code,404)
        self.assertEqual(self.c.get(url.replace('/bob/','/alice/'),
                                    headers={**headers,'X-API-Key':'key-alice'}).status_code,404)
        self.assertEqual(self.c.get(url,headers=headers).status_code,200)
        self.current_revision = 3
        self.assertEqual(self.c.get(url,headers=headers).status_code,404)
        self.current_revision = 2
        self.assertEqual(self.c.get(url,headers=headers).status_code,404)
        url = issued()
        self.deleted = True
        self.assertEqual(self.c.get(url,headers=headers).status_code,404)
        self.assertEqual(len(self.calls),2)

    def test_handles_expire_and_oldest_is_evicted_with_bounded_storage(self):
        post = '/users/bob/inference/tts/voices/'+'b'*32+'/preview?revision=2'
        play = '/users/bob/inference/tts/voices/previews/'
        headers = {'X-API-Key':'key-bob'}
        with patch('server.voice_previews.MAX_PREVIEW_CLIPS', 1):
            first = self.c.post(post,headers=headers).json()['handle']
            second = self.c.post(post,headers=headers).json()['handle']
        self.assertNotEqual(first, second)
        self.assertEqual(self.c.get(play+first,headers=headers).status_code,404)
        self.assertEqual(self.c.get(play+second,headers=headers).status_code,200)
        with patch('server.voice_previews.PREVIEW_TTL_SECONDS', 0):
            expired = self.c.post(post,headers=headers).json()['handle']
        self.assertEqual(self.c.get(play+expired,headers=headers).status_code,404)
        self.assertEqual(len(self.calls),3)

    def test_preview_rejects_other_accounts_and_arbitrary_inputs_before_synthesis(self):
        path = '/users/bob/inference/tts/voices/'+'b'*32+'/preview'
        headers = {'X-API-Key':'key-bob'}
        self.assertEqual(self.c.post(path+'?revision=1').status_code, 401)
        self.assertEqual(self.c.post(path+'?revision=1',headers={'X-API-Key':'key-alice'}).status_code, 401)
        self.assertEqual(self.c.post(path.replace('/bob/', '/alice/')+'?revision=1',
                                     headers={'X-API-Key':'key-alice'}).status_code, 404)
        self.assertEqual(self.c.post(path,headers=headers).status_code, 422)
        self.assertEqual(self.c.post(path+'?revision=0',headers=headers).status_code, 422)
        self.assertEqual(self.c.post(path+'?revision=99',headers=headers).status_code, 404)
        self.assertEqual(self.c.post(path+'?revision=1',headers=headers).status_code, 409)
        self.assertEqual(self.c.post(path+'?revision=1',headers=headers,json={'text':'다른 요청'}).status_code, 422)
        self.assertFalse(self.calls)

    def test_preview_failure_never_returns_invalid_audio_and_releases_synthesis_lock(self):
        path = '/users/bob/inference/tts/voices/'+'b'*32+'/preview?revision=2'
        def preview():
            return self.c.post(path, headers={'X-API-Key':'key-bob'})
        for invalid in (b'', b'\x01', bytes(24000*2*30+2)):
            self.pcm = invalid
            r = preview()
            self.assertEqual(r.status_code, 502)
            self.assertNotEqual(r.headers['content-type'], 'audio/wav')
        del self.pcm
        self.reported_voice = 'c'*32
        self.assertEqual(preview().status_code, 502)
        del self.reported_voice
        self.reported_engine = 'voxcpm2'
        self.assertEqual(preview().status_code, 502)
        del self.reported_engine
        self.backend_status = 503
        self.assertEqual(preview().status_code, 503)
        self.backend_status = 200
        self.assertEqual(preview().status_code, 200)

    def test_abandoned_and_timed_out_previews_release_upstream_and_lock(self):
        path = '/users/bob/inference/tts/voices/'+'b'*32+'/preview'
        self.hold_synthesis = True

        async def disconnect_during_generation():
            self.synthesis_started = asyncio.Event()
            incoming = asyncio.Queue()
            incoming.put_nowait({'type': 'http.request', 'body': b'', 'more_body': False})
            messages = []
            async def send(event):
                messages.append(event)
            scope = {'type':'http', 'asgi':{'version':'3.0'}, 'http_version':'1.1', 'scheme':'http',
                     'method':'POST', 'path':path, 'query_string':b'revision=2',
                     'headers':[(b'x-api-key', b'key-bob')]}
            request = asyncio.create_task(self.c.app(scope, incoming.get, send))
            await asyncio.wait_for(self.synthesis_started.wait(), 2)
            incoming.put_nowait({'type':'http.disconnect'})
            await asyncio.wait_for(request, 2)
            self.assertEqual(messages[0]['status'], 499)

        asyncio.run(disconnect_during_generation())
        self.assertTrue(self.synthesis_cancelled)
        self.synthesis_cancelled = False
        self.synthesis_started = asyncio.Event()
        params, headers = {'revision': 2}, {'X-API-Key':'key-bob'}
        with patch('server.inference_api.PREVIEW_TIMEOUT_SECONDS', 0.1):
            self.assertEqual(self.c.post(path, params=params, headers=headers).status_code, 504)
        self.assertTrue(self.synthesis_cancelled)
        self.hold_synthesis = False
        self.assertEqual(self.c.post(path, params=params, headers=headers).status_code, 200)

    def test_input_limits_and_character_validation(self):
        for payload in ({'text':''},{'text':'a'*2001},{'text':'hi','character_id':'unknown'}):
            self.assertEqual(self.c.post(self.base+'/tts/v1/tts',headers=self.headers,json=payload).status_code,422)
        self.assertEqual(self.c.post(self.base+'/tts/v1/tts',headers=self.headers,content=b'x'*16001).status_code,413)
        self.assertFalse(self.calls)

    def test_switch_model_on_existing_endpoint(self):
        for key in ('voxcpm2', 'qwen-0.6b', 'qwen-1.7b', 'cosyvoice'):
            r = self.c.post(self.base+'/tts/v1/tts', headers=self.headers,
                            json={'text':'안녕하세요.', 'character_id':'cooking', 'tts_model':key})
            self.assertEqual((r.status_code,r.headers.get('x-tts-model')), (200,key))
            request = self.calls[-1]
            self.assertEqual(request.url.port, 18766 if key == 'cosyvoice' else 18786)
            if key != 'cosyvoice':
                self.assertEqual(json.loads(request.content)['tts_model'], 'qwen-1.7b')
                self.assertEqual(r.headers['x-tts-engine'], 'qwen-1.7b')
            else:
                self.assertNotIn('tts_model', json.loads(request.content))
            self.assertEqual(json.loads(request.content)['character_id'], 'cooking')
            self.assertNotIn('x-api-key', request.headers)

    def test_language_is_scoped_to_each_utterance_and_preserves_registered_voice(self):
        path = '/users/bob/inference/tts/v1/tts'
        headers = {'X-API-Key': 'key-bob'}
        for model in ('voxcpm2', 'qwen-0.6b', 'qwen-1.7b'):
            for code in ('ja', 'zh', 'en', 'auto', 'ko'):
                with self.subTest(model=model, code=code):
                    req = {'text': 'こんにちは', 'tts_model': model, 'response_language': code,
                           'custom_voice_id': 'b'*32, 'custom_voice_revision': 2,
                           'ref_text': 'untrusted', 'detected_language': 'untrusted'}
                    r = self.c.post(path, headers=headers, json=req)
                    self.assertEqual(r.status_code, 200)
                    self.assertEqual(r.headers['X-TTS-Model'], model)
                    self.assertEqual(r.headers['X-TTS-Engine'], 'qwen-1.7b')
                    self.assertEqual(r.headers['X-Response-Language'], code)
                    body = json.loads(self.calls[-1].content)
                    self.assertEqual(body['tts_model'], 'qwen-1.7b')
                    self.assertEqual(body.get('response_language', 'ko'), code)
                    self.assertNotIn('ref_text', body)
                    self.assertNotIn('detected_language', body)
                    self.assertEqual(body['voice_reference'], {
                        'owner_key': hashlib.sha256(b'bob').hexdigest(), 'voice_id': 'b'*32, 'revision': 2})
                    self.assertEqual(body['text'], req['text'])

    def test_invalid_and_unconfirmed_language_rejected_without_korean_fallback(self):
        path = self.base+'/tts/v1/tts'
        valid = {'text': 'こんにちは', 'tts_model': 'qwen-1.7b', 'response_language': 'ja'}
        for bad in (None, [], {}, True, 'JA', 'Japanese', 'fr', ''):
            self.assertEqual(self.c.post(path, headers=self.headers,
                                         json=dict(valid, response_language=bad)).status_code, 422)
        self.assertEqual(self.c.post(path, headers=self.headers,
                                     json=dict(valid, tts_model='cosyvoice')).status_code, 422)
        self.assertFalse(self.calls)
        for bad in (None, 'ko', 'zh', 'auto', 'ja, en'):
            self.reported_language = bad
            self.assertEqual(self.c.post(path, headers=self.headers, json=valid).status_code, 502)
        self.reported_language = 'ja'
        self.assertEqual(self.c.post(path, headers=self.headers,
                                     json=dict(valid, response_language='ko')).status_code, 502)
        self.assertEqual(self.c.post(path, headers=self.headers, json=valid).status_code, 200)

    def test_unknown_model_and_unconfirmed_qwen_are_rejected(self):
        url = self.base+'/tts/v1/tts'
        self.assertEqual(self.c.post(url, headers=self.headers, json={'text':'test','tts_model':'unknown'}).status_code,422)
        self.assertFalse(self.calls)
        self.reported_model = 'cosyvoice'
        self.assertEqual(self.c.post(url, headers=self.headers, json={'text':'test','tts_model':'qwen-0.6b'}).status_code,502)
        self.assertEqual(self.c.post(url, headers=self.headers, json={'text':'test'}).status_code, 502)
        del self.reported_model
        for wrong in ('voxcpm2', 'qwen-0.6b', None):
            self.reported_engine = wrong
            self.assertEqual(self.c.post(url, headers=self.headers, json={'text':'test'}).status_code, 502)
        del self.reported_engine
        response = self.c.post(url, headers=self.headers, json={'text':'test'})
        self.assertEqual(response.headers['x-tts-model'], 'qwen-1.7b')
        self.assertEqual(response.headers['x-tts-engine'], 'qwen-1.7b')
        self.assertEqual(json.loads(self.calls[-1].content)['tts_model'], 'qwen-1.7b')

    def test_health_uses_selected_backend(self):
        for params, port in (({}, 18786), ({'tts_model':'qwen-1.7b'}, 18786), ({'tts_model':'voxcpm2'}, 18786),
                             ({'tts_model':'qwen-0.6b'}, 18786), ({'tts_model':'cosyvoice'}, 18766)):
            r = self.c.get(self.base + '/tts/health', params=params, headers=self.headers)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.calls[-1].url.port, port)
        self.loaded_model = 'voxcpm2'
        self.assertEqual(self.c.get(self.base + '/tts/health', headers=self.headers).status_code, 503)

    def test_failure_is_sanitized_and_retry_possible(self):
        self.fail=True
        r=self.c.post(self.base+'/tts/v1/tts',headers=self.headers,json={'text':'hi'})
        self.assertEqual(r.status_code,502)
        self.assertNotIn('traceback',r.text)
        self.fail=False
        self.assertEqual(self.c.post(self.base+'/tts/v1/tts',headers=self.headers,json={'text':'hi'}).status_code,200)

    def test_vlm_private_token_not_user_key_forwarded(self):
        frames=[{'timestamp':t,'jpeg':'test'} for t in (100,105,110)]
        r=self.c.post(self.base+'/vlm/v1/intent',headers=self.headers,json={'request_id':'test','frames':frames})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['request_id'],'test')
        self.assertTrue(self.calls[0].headers['authorization'].startswith('Bearer internal-secret-'))
        self.assertNotIn('x-api-key',self.calls[0].headers)

    def test_client_auth_only_for_own_exact_public_endpoint(self):
        cfg=SimpleNamespace(memory_server_url='https://example.com',memory_user_id='alice',memory_api_key='private',
                            tts_server_url='https://example.com/users/alice/inference/tts',
                            profile=SimpleNamespace(sample_rate=24000),tts_timeout_seconds=90)
        self.assertEqual(CosyVoiceTTSClient.from_config(cfg).api_key,'private')
        cfg.tts_server_url='https://other.example/users/alice/inference/tts'
        self.assertEqual(CosyVoiceTTSClient.from_config(cfg).api_key,'')

    def test_benchmark_variant_one_frame_auth_and_fixed_upstream(self):
        data = {'request_id':'benchmark','variant':'v1','frames':[{'timestamp':110,'jpeg':'test'}]}
        self.assertEqual(self.c.post(self.base+'/vlm/v1/benchmark', json=data).status_code,401)
        r = self.c.post(self.base+'/vlm/v1/benchmark', headers=self.headers, json=data)
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.calls[-1].url.path,'/v1/benchmark')
        self.assertEqual(json.loads(self.calls[-1].content),data)
        self.assertNotIn('x-api-key',self.calls[-1].headers)
        self.assertTrue(self.calls[-1].headers['authorization'].startswith('Bearer internal-secret-'))
        data['variant']='v2'
        self.assertEqual(self.c.post(self.base+'/vlm/v1/benchmark',headers=self.headers,json=data).status_code,422)
        data.pop('variant')
        self.assertEqual(self.c.post(self.base+'/vlm/v1/intent',headers=self.headers,json=data).status_code,422)

    def test_legacy_benchmark_triplet_fixed_route_and_invalid_requests_do_not_forward(self):
        data = {'request_id': 'legacy', 'variant': 'v2_legacy',
                'frames': [{'timestamp': t, 'jpeg': 'test'} for t in (100, 105, 110)]}
        route = self.base+'/vlm/v1/benchmark'
        self.assertEqual(self.c.post(route, json=data).status_code, 401)
        self.assertFalse(self.calls)
        result = self.c.post(route, headers=self.headers, json=data)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.calls[-1].url.path, '/v1/benchmark')
        self.assertEqual(json.loads(self.calls[-1].content), data)
        self.assertNotIn('x-api-key', self.calls[-1].headers)
        for bad in (dict(data, frames=data['frames'][:1]),
                    dict(data, frames=[dict(timestamp=t, jpeg='test') for t in (100, 103, 110)]),
                    dict(data, url='http://untrusted'), dict(data, variant='legacy_unknown')):
            self.assertEqual(self.c.post(route, headers=self.headers, json=bad).status_code, 422)
        self.assertEqual(len(self.calls), 1)


class LanguageClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_utterance_preserves_pinned_voice_and_language_and_legacy_shape(self):
        base = CosyVoiceTTSClient('https://example.invalid/tts', api_key='test-key', tts_model='qwen-1.7b',
                                  custom_voice_id='b'*32, custom_voice_revision=2)
        for code in ('ja', 'en', 'zh', 'auto', 'ko'):
            client = base.with_response_language(code)
            self.assertEqual(base.response_language, 'ko')
            response = Mock()
            response.headers = {'X-TTS-Model': base.tts_model, 'X-Sample-Rate': '24000',
                                'X-Voice-ID': 'b'*32, 'X-Voice-Revision': '2'}
            if code != 'ko':
                response.headers['X-Response-Language'] = code
            response.read.side_effect = [b'x', b'']
            with patch('tts_client.urlopen', return_value=response) as mock:
                self.assertEqual([b async for b in client.stream_pcm('テスト')], [b'x'])
                data = json.loads(mock.call_args.args[0].data)
                self.assertEqual(data.get('response_language', 'ko'), code)
                self.assertEqual((data['custom_voice_id'], data['custom_voice_revision']), ('b'*32, 2))
                if code == 'ko':
                    self.assertNotIn('response_language', data)
        default = CosyVoiceTTSClient('http://localhost:18766')
        self.assertIs(default.with_response_language('ja'), default)
        for invalid in ('jp', 'invalid', [], {}, None, False):
            with self.assertRaises(ValueError):
                base.with_response_language(invalid)

    async def test_client_checks_language_before_first_audio_byte(self):
        pinned = CosyVoiceTTSClient('https://example.invalid/tts', tts_model='qwen-0.6b').with_response_language('ja')
        for actual in (None, 'ko', 'zw', 'en'):
            response = Mock()
            response.headers = {'X-TTS-Model': pinned.tts_model, 'X-Sample-Rate': '24000'}
            if actual is not None:
                response.headers['X-Response-Language'] = actual
            with patch('tts_client.urlopen', return_value=response):
                with self.assertRaises(TTSModelMismatchError):
                    await anext(pinned.stream_pcm('テスト'))
            response.read.assert_not_called()
            response.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
