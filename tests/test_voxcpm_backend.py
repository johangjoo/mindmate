import http.client
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tts_experiments/cosyvoice3"))
from voxcpm_server import VoxHandler, VoxServer, VoxVoices, pcm_stream
from reference_voice import ReferenceVoice, ReferenceVoiceError


class VoxBackendTest(unittest.TestCase):
    def test_resample_keeps_last_samples_and_streams_before_end(self):
        try:
            import soxr
        except ImportError:
            self.skipTest("Run with the speech server's soxr dependency")
        x = np.zeros(48000, dtype=np.float32)
        x[10:100] = .3
        x[-100:] = .6
        packets = list(pcm_stream([x[:4445], x[4445:-11], x[-11:]]))
        self.assertGreater(len(packets), 1)
        self.assertEqual(b''.join(packets), b''.join(pcm_stream([x])))
        samples = np.frombuffer(b''.join(packets), dtype='<i2')
        self.assertEqual(samples.size, 24000)
        self.assertGreater(samples[-5], 12000)

    def test_reference_is_validated_on_cache_hit(self):
        state = VoxVoices({}, None)
        state.model = Mock()
        ref = ReferenceVoice('a'*64, 'b'*32, 1, Path('fake.wav'), 'fixture', 'hash')
        changed = ReferenceVoice('a'*64, 'b'*32, 1, Path('fake.wav'), 'other', 'different')
        missing = ReferenceVoiceError('voice_reference_not_found', 404)
        with patch('voxcpm_server.load_reference', side_effect=[ref, ref, changed, missing]):
            first = state.prepare('study', {})
            self.assertIs(first, state.prepare('cooking', {}))
            state.model.build_prompt_cache.assert_called_once_with(
                prompt_wav_path='fake.wav', reference_wav_path='fake.wav', prompt_text='fixture')
            with self.assertRaises(ReferenceVoiceError):
                state.prepare('study', {})
            with self.assertRaises(ReferenceVoiceError) as ctx:
                state.prepare('study', {})
            self.assertEqual(ctx.exception.status, 404)

    def test_canonical_and_legacy_clients_use_one_resident_engine(self):
        class Quiet(VoxHandler):
            def log_message(self, *args):
                pass
        def stream(*args, **kw):
            yield b'\x01\x00'
            yield b'\x03\x00'
        with VoxServer(('127.0.0.1', 0), Quiet) as server:
            server.voices = SimpleNamespace(
                stream=Mock(side_effect=stream), engine='voxcpm2', key='voxcpm2',
                lock=threading.Lock(), profiles={'study': object()})
            server.default_character = 'study'
            server.warmup()
            worker = threading.Thread(target=server.serve_forever, args=(.02,))
            worker.start()
            try:
                for requested in ('voxcpm2', 'qwen-1.7b', 'qwen-0.6b'):
                    client = http.client.HTTPConnection(*server.server_address, timeout=3)
                    try:
                        client.request('POST', '/v1/tts', json.dumps({
                            'tts_model': requested, 'character_id': 'study', 'text': 'test',
                            'voice_reference': {'owner_key': 'a'*64, 'voice_id':'b'*32, 'revision':2}}))
                        response = client.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.headers['X-TTS-Model'], requested)
                        self.assertEqual(response.headers['X-TTS-Engine'], 'voxcpm2')
                        self.assertEqual(response.headers['X-Sample-Rate'], '24000')
                        self.assertEqual(response.headers['X-Voice-Revision'], '2')
                        self.assertEqual(response.headers['X-Response-Language'], 'ko')
                        self.assertEqual(response.read(), b'\x01\x00\x03\x00')
                        self.assertEqual(server.voices.stream.call_args.args[0], 'voxcpm2')
                    finally:
                        client.close()
            finally:
                server.shutdown()
                worker.join(3)
