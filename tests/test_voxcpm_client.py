"""VoxCPM2 account selection and transport contract, without network or devices."""
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError


class VoxCPMClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = CosyVoiceTTSClient('https://example.invalid/users/demo/inference/tts',
                                      api_key='test-only', tts_model='voxcpm2')
        self.headers = {'X-TTS-Model': 'voxcpm2', 'X-TTS-Engine': 'voxcpm2',
                        'X-Sample-Rate': '24000', 'X-Response-Language': 'ko'}

    async def test_existing_recordings_pin_revision_without_reuploading_or_switching_engines(self):
        for saved_model in ('qwen-0.6b', 'qwen-1.7b', 'voxcpm2'):
            choice = dict(voice_id='a' * 32, revision=7, tts_model=saved_model)
            account = {'selection': choice}
            if saved_model != 'qwen-0.6b':
                account['preference'] = dict(choice, mode='custom')
            pcm = BytesIO(b'\x01\x10' * 4097)
            pcm.headers = {**self.headers, 'X-Voice-ID': choice['voice_id'],
                           'X-Voice-Revision': '7', 'X-Response-Language': 'ja'}
            health = dict(status='ready', loaded_model='voxcpm2', sample_rate=24000)
            replies = [BytesIO(json.dumps(item).encode()) for item in (account, health)] + [pcm]
            with self.subTest(saved_model=saved_model), patch('tts_client.urlopen', side_effect=replies) as send:
                selected = (await self.base.with_account_voice()).with_response_language('ja')
                self.assertEqual(await selected.verify(), health)
                blocks = [chunk async for chunk in selected.stream_pcm('こんにちは。')]
                self.assertEqual(b''.join(blocks), b'\x01\x10' * 4097)
                account_req, verify, speech = [call.args[0] for call in send.call_args_list]
                self.assertTrue(account_req.full_url.endswith('/users/demo/voices'))
                self.assertIn('tts_model=voxcpm2', verify.full_url)
                self.assertIn('custom_voice_revision=7', verify.full_url)
                self.assertEqual(json.loads(speech.data), dict(
                    text='こんにちは。', character_id='study', tts_model='voxcpm2',
                    custom_voice_id=choice['voice_id'], custom_voice_revision=7, response_language='ja'))

    async def test_native_realtime_choice_bypasses_external_synthesis(self):
        data = dict(selection=None, realtime_voices=['cedar'], preference=dict(mode='realtime', voice='cedar'))
        with patch.object(CosyVoiceTTSClient, '_read_json', return_value=data):
            self.assertEqual(await self.base.with_account_voice(), 'cedar')

    async def test_wrong_loaded_model_is_not_ready(self):
        for model in (None, 'qwen-1.7b', 'cosyvoice'):
            with self.subTest(model=model), patch.object(CosyVoiceTTSClient, '_read_json',
                    return_value=dict(status='ready', loaded_model=model, sample_rate=24000)):
                with self.assertRaises(TTSModelMismatchError):
                    await self.base.verify()

    async def test_voxcpm_rejects_unexpected_headers_before_playback(self):
        for changes in ({'X-TTS-Model': 'qwen-1.7b'}, {'X-TTS-Engine': 'cuda-graph'},
                        {'X-TTS-Engine': None}, {'X-Sample-Rate': '48000'},
                        {'X-Response-Language': 'zh'}, {'X-Response-Language': None}):
            response = BytesIO(b'xx')
            response.headers = {k: v for k, v in {**self.headers, **changes}.items() if v is not None}
            with self.subTest(changes=changes), patch('tts_client.urlopen', return_value=response):
                with self.assertRaises(RuntimeError):
                    await anext(self.base.stream_pcm('한국어'))
                self.assertTrue(response.closed)
