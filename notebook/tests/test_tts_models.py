import asyncio
from dataclasses import FrozenInstanceError
import io
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError, TTS_MODELS
from pc_test_app.backend import Desk, ObservedTTS
from pc_test_app.voice_settings import VoiceSettings
from console_session import run_console_session
from test_gesture_session import FakeClient, FakeAudio, until


class ModelClientTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, model, headers):
        response = io.BytesIO(b'\x01\x00' * 20)
        response.headers = headers
        client = CosyVoiceTTSClient('https://example.test/users/test/inference/tts',
                                    api_key='fake-test-key', tts_model=model)
        with patch('tts_client.urlopen', return_value=response) as open_request:
            chunks = [chunk async for chunk in client.stream_pcm('test speech', 'cooking')]
        request = open_request.call_args.args[0]
        expected = dict(text='test speech', character_id='cooking', tts_model=model)
        if model != 'cosyvoice':
            expected['response_language'] = 'ko'
        self.assertEqual(json.loads(request.data), expected)
        self.assertEqual(request.get_header('X-api-key'), 'fake-test-key')
        self.assertEqual(request.full_url, 'https://example.test/users/test/inference/tts/v1/tts')
        self.assertTrue(response.closed)
        return b''.join(chunks)

    async def test_all_model_ids_payload_auth_and_matching_header(self):
        for model in TTS_MODELS:
            with self.subTest(model=model):
                self.assertEqual(await self.request(model, {'X-TTS-Model': model, 'X-Sample-Rate': '24000'}),
                                 b'\x01\x00' * 20)

    async def test_only_legacy_cosyvoice_can_omit_model_header(self):
        await self.request('cosyvoice', {'X-Sample-Rate': '24000'})
        for model in TTS_MODELS:
            for actual in (None, '', 'unknown', *TTS_MODELS):
                if actual == model or (actual is None and model == 'cosyvoice'):
                    continue
                response = Mock(headers={'X-Sample-Rate': '24000'})
                if actual is not None:
                    response.headers['X-TTS-Model'] = actual
                with self.subTest(model=model, actual=actual), patch('tts_client.urlopen', return_value=response):
                    with self.assertRaises(TTSModelMismatchError):
                        _ = [c async for c in CosyVoiceTTSClient('https://example.test', tts_model=model).stream_pcm('x')]
                response.read.assert_not_called()
                response.close.assert_called_once()

    async def test_wrong_sample_rate_still_rejects_before_pcm(self):
        response = Mock(headers={'X-TTS-Model': 'qwen-0.6b', 'X-Sample-Rate': '22050'})
        with patch('tts_client.urlopen', return_value=response), self.assertRaises(RuntimeError):
            _ = [c async for c in CosyVoiceTTSClient('https://example.test', tts_model='qwen-0.6b').stream_pcm('x')]
        response.read.assert_not_called()
        response.close.assert_called_once()

    def test_invalid_selection_and_mutation_rejected(self):
        for value in ('Qwen', '', None, True, [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CosyVoiceTTSClient('https://example.test', tts_model=value)
        client = CosyVoiceTTSClient('https://example.test')
        with self.assertRaises(FrozenInstanceError):
            client.tts_model = 'qwen-1.7b'

    def test_config_model_selection_preserves_exact_auth_boundary(self):
        cfg = SimpleNamespace(memory_server_url='https://example.test', memory_user_id='a b',
            memory_api_key='fake-key', tts_server_url='https://example.test/users/a%20b/inference/tts',
            profile=SimpleNamespace(sample_rate=24000), tts_timeout_seconds=80)
        client = CosyVoiceTTSClient.from_config(cfg, tts_model='qwen-1.7b')
        self.assertEqual((client.tts_model, client.api_key), ('qwen-1.7b', 'fake-key'))
        cfg.tts_server_url = 'https://other.test/v1'
        self.assertEqual(CosyVoiceTTSClient.from_config(cfg, tts_model='qwen-1.7b').api_key, '')


class VoiceSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'voice.json'

    def test_default_and_atomic_model_only_roundtrip(self):
        settings = VoiceSettings(self.path)
        self.assertEqual(settings.model, 'cosyvoice')
        self.assertFalse(self.path.exists())
        for model in TTS_MODELS:
            settings.save(model)
            self.assertEqual(json.loads(self.path.read_text()), {'schema': 1, 'tts_model': model})
            self.assertEqual(VoiceSettings(self.path).model, model)
        self.assertEqual(list(self.path.parent.glob('.voice-*.tmp')), [])

    def test_failed_save_keeps_old_file_and_live_model(self):
        settings = VoiceSettings(self.path)
        settings.save('qwen-0.6b')
        before = self.path.read_bytes()
        with patch('pc_test_app.voice_settings.os.replace', side_effect=PermissionError('private-path')):
            with self.assertRaisesRegex(ValueError, '선택은 변경되지') as error:
                settings.save('qwen-1.7b')
        self.assertNotIn('private-path', str(error.exception))
        self.assertEqual(settings.model, 'qwen-0.6b')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(settings.save_error)
        self.assertEqual(list(self.path.parent.glob('.voice-*.tmp')), [])
        settings.save('qwen-1.7b')
        self.assertFalse(settings.save_error)

    def test_corrupt_unknown_or_oversized_settings_default_without_rewrite(self):
        for raw in ('invalid', '[]', '{"schema":true,"tts_model":"qwen-0.6b"}',
                    '{"schema":1,"tts_model":"unknown"}',
                    '{"schema":1,"tts_model":"qwen-0.6b","key":"ignored"}', 'x'*4097):
            self.path.write_text(raw, encoding='utf-8')
            settings = VoiceSettings(self.path)
            self.assertTrue(settings.load_error)
            self.assertEqual(settings.model, 'cosyvoice')
            self.assertEqual(self.path.read_text(encoding='utf-8'), raw)
            settings.save('cosyvoice')
            self.assertFalse(settings.load_error)

    def test_invalid_value_never_creates_a_file(self):
        settings = VoiceSettings(self.path)
        with self.assertRaises(ValueError):
            settings.save('qwen-unknown')
        self.assertFalse(self.path.exists())


class ModelDeskTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_selection_is_locked_and_preserves_session_character_transcript_and_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'voice.json'
            desk = Desk(voice_settings_path=path)
            desk.session_started = time.monotonic()
            desk.session_task = asyncio.create_task(asyncio.Event().wait())
            desk.ui.update(mode='speaking')
            desk.ui.activate_character('cooking')
            desk.transcripts.append({'id': 1, 'role': 'assistant', 'text': 'unchanged'})
            original = desk.session_task
            try:
                with self.assertRaises(ValueError):
                    await desk.command({'type': 'tts_model', 'model': 'qwen-1.7b'})
                self.assertIs(desk.session_task, original)
                self.assertFalse(original.done())
                self.assertEqual(desk.snapshot()['tts_model'], 'cosyvoice')
                self.assertEqual(desk.ui.character_id, 'cooking')
                self.assertEqual(list(desk.transcripts)[0]['text'], 'unchanged')
                self.assertFalse(path.exists())
                with self.assertRaises(ValueError):
                    await desk.command({'type': 'options', 'output': 'realtime_audio'})
                await desk.command({'type': 'stop'})
                self.assertTrue(desk.gesture.take_stop())
                self.assertIs(desk.session_task, original)
            finally:
                original.cancel()
                await asyncio.gather(original, return_exceptions=True)

    async def test_invalid_command_no_change_and_direct_audio_selection_retained(self):
        desk = Desk()
        for message in ({'type':'tts_model','model':'unknown'}, {'type':'tts_model'},
                        {'type':'tts_model','model':'qwen-0.6b','output':'realtime_audio'}):
            with self.assertRaises(ValueError):
                await desk.command(message)
        self.assertEqual(desk.voice_settings.model, 'cosyvoice')
        await desk.command({'type':'tts_model','model':'qwen-0.6b'})
        await desk.command({'type':'options','output':'realtime_audio'})
        self.assertEqual(desk.output, 'realtime_audio')
        self.assertEqual(desk.effective_tts_model, 'qwen-0.6b')
        self.assertEqual(desk.voice_settings.model, 'cosyvoice')
        await desk.command({'type':'options','output':'cosyvoice_tts'})
        self.assertEqual(desk.effective_tts_model, 'qwen-0.6b')

    async def test_observer_pins_all_chunks_but_next_utterance_uses_selection(self):
        desk = Desk()
        observed = ObservedTTS(CosyVoiceTTSClient('https://example.test'), desk)
        calls = []
        async def fake_stream(client, text, character_id='study'):
            calls.append((client.tts_model, text, character_id))
            yield b'pcm'
        with patch.object(CosyVoiceTTSClient, 'stream_pcm', fake_stream):
            first = observed.for_utterance()
            await desk.command({'type':'tts_model','model':'qwen-0.6b'})
            for text in ('part1', 'part2'):
                _ = [c async for c in first.stream_pcm(text, character_id='cooking')]
            _ = [c async for c in observed.for_utterance().stream_pcm('next')]
        self.assertEqual([c[0] for c in calls], ['cosyvoice', 'cosyvoice', 'qwen-0.6b'])
        self.assertEqual(calls[1][2], 'cooking')


class ModelConversationTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_mismatch_queues_no_audio_keeps_session_and_recovers_next_reply(self):
        client, audio, desk = FakeClient(), FakeAudio(), Desk()
        calls = []
        async def fake_stream(tts, text, character_id='study'):
            calls.append(tts.tts_model)
            if tts.tts_model == 'qwen-0.6b':
                raise TTSModelMismatchError('mismatch')
            yield b'pcm'
        desk.voice_settings.save('qwen-0.6b')
        tts = ObservedTTS(CosyVoiceTTSClient('https://example.test'), desk)
        with patch('console_session.poll_console_command', return_value=None), \
                patch.object(CosyVoiceTTSClient, 'stream_pcm', fake_stream):
            task = asyncio.create_task(run_console_session(client, audio, 60, False, tts_client=tts, ui=desk.ui))
            try:
                await until(lambda: client.connect.await_count == 1)
                async def reply(rid):
                    for event in ({'type':'response.created','response':{'id':rid}},
                        {'type':'response.output_text.done','response_id':rid,'text':'test utterance'},
                        {'type':'response.done','response':{'id':rid,'output':[]}}):
                        await client.events.put(event)
                await reply('first')
                await until(lambda: '서버 응답이 다릅니다' in desk.ui.state['notice'])
                self.assertEqual(audio.queued, [])
                self.assertFalse(task.done())
                await desk.command({'type':'tts_model','model':'cosyvoice'})
                await reply('second')
                await until(lambda: len(audio.queued) == 1)
                self.assertEqual(desk.ui.state['notice'], '')
                self.assertEqual(calls, ['qwen-0.6b','cosyvoice'])
                client.connect.assert_awaited_once()
                client.close.assert_not_awaited()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_switch_mid_utterance_keeps_chunks_then_next_reply_changes_without_reconnect(self):
        client, audio, desk = FakeClient(), FakeAudio(), Desk()
        started, release = asyncio.Event(), asyncio.Event()
        calls = []
        async def fake_stream(tts, text, character_id='study'):
            calls.append(tts.tts_model)
            if len(calls) == 1:
                started.set()
                await release.wait()
            yield b'pcm'
        tts = ObservedTTS(CosyVoiceTTSClient('https://example.test'), desk)
        with patch('console_session.poll_console_command', return_value=None), \
                patch('console_session.split_spoken_tts_text', side_effect=lambda text, **kw: [text+'1', text+'2']), \
                patch.object(CosyVoiceTTSClient, 'stream_pcm', fake_stream):
            task = asyncio.create_task(run_console_session(client, audio, 60, False,
                tts_client=tts, ui=desk.ui, character_id='cooking'))
            try:
                await until(lambda: client.connect.await_count == 1)
                async def reply(rid):
                    for event in ({'type':'response.created','response':{'id':rid}},
                        {'type':'response.output_text.done','response_id':rid,'text':'test utterance'},
                        {'type':'response.done','response':{'id':rid,'output':[]}}):
                        await client.events.put(event)
                await reply('first')
                await asyncio.wait_for(started.wait(), 2)
                await desk.command({'type':'tts_model','model':'qwen-1.7b'})
                release.set()
                await until(lambda: len(audio.queued) == 2)
                audio.buffered = 0
                await reply('second')
                await until(lambda: len(audio.queued) == 4)
                self.assertEqual(calls, ['cosyvoice','cosyvoice','qwen-1.7b','qwen-1.7b'])
                client.connect.assert_awaited_once()
                client.close.assert_not_awaited()
                self.assertFalse(task.done())
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
