import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
import wave

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server.voice_api import create_router
from server.voice_profiles import REALTIME_VOICES, VoiceService, owner_key
from server.voice_transcription import MAX_UPLOAD_BYTES


class VoiceApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        def processor(directory):
            self.calls.append(directory)
            audio = Path(directory) / 'reference.wav'
            with wave.open(str(audio), 'wb') as stream:
                stream.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                stream.writeframes(b'\xe8\x03' * 72000)
            return dict(transcript='fixture text', duration_s=3, audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest())
        self.service = VoiceService(self.tmp.name, processor)
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != 'key-' + user_id:
                raise HTTPException(401)
        self.app = FastAPI()
        self.app.include_router(create_router(auth, service=self.service))
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.base = '/users/alice/voices'
        self.headers = {'X-API-Key': 'key-alice'}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def upload(self):
        response = self.client.post(self.base, params={'name': 'sample'}, headers=self.headers, content=b'RIFF0000WAVEfixture')
        self.assertEqual(response.status_code, 202)
        voice = response.json()
        for _ in range(100):
            voice = self.client.get(self.base+'/'+voice['voice_id'], headers=self.headers).json()
            if voice['status'] != 'processing':
                return voice
            time.sleep(.01)
        self.fail('mock processing timeout')

    def test_auth_and_cross_user_isolation_before_processing(self):
        self.assertEqual(self.client.post(self.base, content=b'RIFF0000WAVE').status_code, 401)
        self.assertEqual(self.client.get('/users/bob/voices', headers=self.headers).status_code, 401)
        self.assertFalse(self.calls)
        voice = self.upload()
        url = '/users/bob/voices/' + voice['voice_id']
        self.assertEqual(self.client.get(url, headers={'X-API-Key': 'key-bob'}).status_code, 404)

    def test_upload_review_confirm_select_edit_clear_delete(self):
        voice = self.upload()
        self.assertEqual(voice['status'], 'review')
        url = self.base + '/' + voice['voice_id']
        selected = dict(voice_id=voice['voice_id'], revision=1, tts_model='qwen-0.6b')
        self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers, json=selected).status_code, 409)
        r = self.client.patch(url, headers=self.headers, json={'transcript': 'checked text'})
        self.assertEqual((r.status_code, r.json()['status'], r.json()['revision']), (200, 'ready', 1))
        r = self.client.put(self.base+'/selection', headers=self.headers, json=selected)
        self.assertEqual(r.json(), {'selection': selected})
        listing = self.client.get(self.base, headers=self.headers).json()
        self.assertEqual(listing['selection'], selected)
        self.assertNotIn('owner_key', str(listing))
        self.assertNotIn(self.tmp.name, str(listing))
        self.assertEqual(self.client.patch(url, headers=self.headers, json={'transcript': 'edited'}).json()['revision'], 2)
        self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers, json=selected).status_code, 409)
        self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers, json={'voice_id': None}).json(), {'selection': None})
        r = self.client.delete(url, headers=self.headers)
        self.assertEqual((r.status_code, r.json()), (200, {'deleted': True, 'selection': None}))
        self.assertEqual(self.client.get(url, headers=self.headers).status_code, 404)

    def test_explicit_realtime_save_is_atomic_and_scoped(self):
        url = self.base + '/preferences'
        initial = self.client.get(url, headers=self.headers)
        empty = dict(version=0, preference=None, realtime_voices=list(REALTIME_VOICES))
        self.assertEqual(initial.json(), empty)
        self.assertIn('no-store', initial.headers['cache-control'])
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertFalse((Path(self.tmp.name)/owner_key('alice')/'selection.json').exists())
        selected = {'mode':'realtime', 'voice':'marin'}
        body = {'preference':selected, 'expected_version':0}
        for bad in (dict(mode='realtime',voice='unavailable'), dict(mode='realtime',voice='ash',output='tts'),
                    {'mode':'custom'}, [], ''):
            self.assertEqual(self.client.put(url, headers=self.headers, json=dict(body,preference=bad)).status_code, 422)
        self.assertEqual(self.client.put(url, headers=self.headers, json=dict(body,expected_version=False)).status_code, 422)
        self.assertEqual(self.client.put(url, headers=self.headers, json={'expected_version':0}).status_code,422)
        self.assertEqual(self.client.get(url, headers=self.headers).json(), empty)
        saved = self.client.put(url, headers=self.headers, json=body)
        self.assertEqual(saved.json(), dict(empty, preference=selected, version=1))
        self.assertEqual(self.client.put(url, headers=self.headers, json=body).json(), saved.json())
        stale = self.client.put(url, headers=self.headers, json=dict(body,preference={'mode':'realtime','voice':'ash'}))
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.client.get('/users/bob/voices/preferences', headers={'X-API-Key':'key-bob'}).json(), empty)
        # Identical explicit save is a no-op and an older client's "clear custom" preserves Realtime.
        self.assertEqual(self.client.put(url, headers=self.headers, json=dict(body,expected_version=1)).json(),saved.json())
        self.client.put(self.base+'/selection', headers=self.headers, json={'voice_id':None}).raise_for_status()
        listed = self.client.get(self.base, headers=self.headers).json()
        self.assertEqual((listed['preference'],listed['version'],listed['selection']),(selected,1,None))
        self.assertEqual(VoiceService(self.tmp.name).preferences('alice'), saved.json())

    def test_legacy_choice_and_explicit_custom_revision_keep_the_saved_voice(self):
        voice = self.upload()
        url = self.base+'/'+voice['voice_id']
        prefs = self.base+'/preferences'
        choice = dict(voice_id=voice['voice_id'], revision=1, tts_model='qwen-1.7b')
        request = dict(preference=dict(mode='custom', **choice), expected_version=0)
        self.assertEqual(self.client.put(prefs, json=request, headers=self.headers).status_code, 409)
        self.client.patch(url, headers=self.headers, json={'transcript':'first reviewed'}).raise_for_status()
        # Fixture matches the on-disk schema used before preference versions existed.
        path = Path(self.tmp.name)/owner_key('alice')/'selection.json'
        path.write_text(json.dumps({'schema':1,'selection':choice}), encoding='utf-8')
        initial = self.client.get(prefs, headers=self.headers).json()
        self.assertEqual((initial['preference'],initial['version']),(request['preference'],0))
        self.assertEqual(self.client.delete(url, params={'require_unselected':True}, headers=self.headers).status_code,409)
        self.assertEqual(self.client.put('/users/bob/voices/preferences', json=request,
                                        headers={'X-API-Key':'key-bob'}).status_code,404)
        saved = self.client.put(prefs, json=request, headers=self.headers).json()
        self.assertEqual(saved['version'],1)
        guard = self.client.patch(url, params={'require_unselected':True}, headers=self.headers,
                                  json={'transcript':'protected edit'})
        self.assertEqual(guard.status_code,409)
        self.assertEqual(self.client.get(url, headers=self.headers).json()['revision'],1)
        self.client.patch(url, headers=self.headers, json={'transcript':'second reviewed'}).raise_for_status()
        self.assertEqual(self.client.get(prefs, headers=self.headers).json(),saved)
        self.assertEqual(self.client.delete(url, headers=self.headers).status_code,409)
        fresh = dict(preference={'mode':'realtime','voice':'cedar'}, expected_version=saved['version'])
        self.client.put(prefs, headers=self.headers, json=fresh).raise_for_status()
        self.client.delete(url, params={'require_unselected':True}, headers=self.headers).raise_for_status()
        self.assertEqual(self.client.get(prefs, headers=self.headers).json()['preference'],fresh['preference'])

    def test_restore_device_output_after_realtime_and_custom_requires_explicit_save(self):
        url = self.base+'/preferences'
        voice = self.upload()
        personal = self.base+'/'+voice['voice_id']
        self.client.patch(personal, headers=self.headers, json={'transcript':'confirmed'}).raise_for_status()
        choices = [{'mode':'realtime','voice':'cedar'},
                   {'mode':'custom','voice_id':voice['voice_id'],'revision':1,'tts_model':'qwen-1.7b'}]
        def save(version, preference):
            return self.client.put(url, headers=self.headers, json={'expected_version':version,'preference':preference})
        version = 0
        for choice in choices:
            saved = save(version, choice)
            saved.raise_for_status()
            version = saved.json()['version']
            self.assertEqual(save(version - 1, None).status_code,409)
            self.assertEqual(self.client.get(url, headers=self.headers).json()['preference'],choice)
            restored = save(version, None)
            restored.raise_for_status()
            self.assertEqual(save(version, None).json(), restored.json())
            self.assertEqual(restored.json()['version'], version + 1)
            version = restored.json()['version']
            self.assertIsNone(restored.json()['preference'])
            self.assertIsNone(self.client.get(self.base, headers=self.headers).json()['selection'])
        self.assertEqual(VoiceService(self.tmp.name).preferences('alice')['version'], version)
        self.client.delete(personal, headers=self.headers, params={'require_unselected':True}).raise_for_status()

    def test_upload_limits_format_and_strict_json(self):
        r = self.client.post(self.base+'?name=sample', headers={**self.headers, 'Content-Length': str(MAX_UPLOAD_BYTES+1)}, content=b'')
        self.assertEqual(r.status_code, 413)
        r = self.client.post(self.base+'?name=sample', headers=self.headers, content=b'#EXTM3U\nhttp://other')
        self.assertEqual(r.status_code, 422)
        self.assertFalse(self.calls)
        for value in (b'{"voice_id":null,"voice_id":"x"}', b'[]', b'{"voice_id":null,"extra":1}'):
            self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers, content=value).status_code, 422)
        voice = self.upload()
        for body in ({'transcript':''}, {'transcript':'ok','path':'/secret'}, {'transcript':42}):
            self.assertEqual(self.client.patch(self.base+'/'+voice['voice_id'], headers=self.headers, json=body).status_code, 422)

    def test_detected_language_and_original_japanese_survive_api_confirmation(self):
        processor = self.service.transcriber
        original_text = '今日はいい天気ですね。'
        self.service.transcriber = lambda directory: dict(processor(directory),
                transcript=original_text, detected_language='ja')
        voice = self.upload()
        self.assertEqual((voice['detected_language'], voice['transcript']), ('ja', original_text))
        confirmed_text = original_text + '散歩に行きましょう。'
        result = self.client.patch(self.base+'/'+voice['voice_id'], headers=self.headers,
                json={'transcript': confirmed_text})
        self.assertEqual(result.status_code, 200)
        self.assertEqual((result.json()['detected_language'], result.json()['transcript']), ('ja', confirmed_text))
        listed = self.client.get(self.base, headers=self.headers).json()['voices'][0]
        self.assertEqual((listed['detected_language'], listed['transcript']), ('ja', confirmed_text))


if __name__ == '__main__':
    unittest.main()
