"""Pi session boundaries with fake services; no devices, API calls or DB writes."""
import asyncio
import io
import itertools
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import config
import main
from memory_server_client import MemoryContextUnavailable
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError


class UI:
    def __init__(self, enabled=True):
        self.state = {'memory_enabled': enabled}
        self.character_id = 'study'

    def update(self, **changes):
        self.state.update(changes)

    def take_character_request(self):
        return None


def app_config(profile='pi'):
    with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-only', 'MINDMATE_PROFILE': profile,
                                 'MINDMATE_OUTPUT_MODE': 'realtime_audio'}, clear=True), \
            patch.object(config, 'load_assistant_profile', return_value=SimpleNamespace(wake_engine='sherpa')):
        result = config.load_config()
    return result


class PiConfigurationTests(unittest.TestCase):
    def test_pc_and_pi_default_to_qwen_for_external_voice(self):
        pi = app_config()
        pc = app_config('pc')
        self.assertEqual((pi.tts_model, pi.output_mode), ('qwen-1.7b', 'cosyvoice_tts'))
        self.assertEqual((pc.tts_model, pc.output_mode), ('qwen-1.7b', 'realtime_audio'))


class PiWakeSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = SimpleNamespace(profile_name='pi', profile=SimpleNamespace(
            wake_engine='sherpa', wake_phrases=('진석아', '진서가')))
        self.memory = SimpleNamespace(enabled=True)
        self.detector = SimpleNamespace(set_wake_phrases=Mock())

    async def test_idle_refresh_keeps_last_aliases_during_failure_and_replaces_on_rename(self):
        responses = [('형주', ('형쥬야',)), TimeoutError(), ValueError('wrong user'), ('하늘', ())]
        tick, resume = asyncio.Event(), asyncio.Event()

        async def sleep(seconds):
            self.assertEqual(seconds, 8)
            tick.set()
            await resume.wait()
            resume.clear()

        with patch.object(main, 'fetch_wake_profile', side_effect=responses), \
                patch.object(main.asyncio, 'sleep', side_effect=sleep):
            async with main._idle_wake_sync(self.cfg, self.memory, self.detector):
                setter = self.detector.set_wake_phrases
                for _ in range(3):
                    await asyncio.wait_for(tick.wait(), 1)
                    setter.assert_called_once_with(('형주야', '형주', '형쥬야'))
                    tick.clear()
                    resume.set()
                await asyncio.wait_for(tick.wait(), 1)
                setter.assert_called_with(('하늘아', '하늘'))
                self.assertEqual(setter.call_count, 2)

    async def test_wake_cancels_unfinished_request_before_handoff(self):
        started, stopped = asyncio.Event(), asyncio.Event()

        async def fetch(config):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with patch.object(main, 'fetch_wake_profile', side_effect=fetch):
            async with main._idle_wake_sync(self.cfg, self.memory, self.detector):
                await asyncio.wait_for(started.wait(), 1)
            self.assertTrue(stopped.is_set())
            self.detector.set_wake_phrases.assert_not_called()

    async def test_skip_pc_porcupine_and_unconfigured_account(self):
        for device, engine, enabled in [('pc', 'sherpa', True), ('pi', 'porcupine', True),
                                        ('pi', 'sherpa', False)]:
            self.cfg.profile_name, self.cfg.profile.wake_engine, self.memory.enabled = device, engine, enabled
            with self.subTest(device=device, engine=engine, enabled=enabled), \
                    patch.object(main, 'fetch_wake_profile') as fetch:
                async with main._idle_wake_sync(self.cfg, self.memory, self.detector):
                    await asyncio.sleep(0)
                fetch.assert_not_awaited()


class PiTTSContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_native_uses_the_named_voice_and_never_needs_qwen_health(self):
        base = CosyVoiceTTSClient('https://example.invalid/users/fixture/inference/tts',
                                  api_key='fixture', tts_model='qwen-1.7b')
        library = dict(version=3, selection=None, realtime_voices=['marin','cedar'],
                       preference={'mode':'realtime','voice':'cedar'})
        ui = UI()
        with patch.object(CosyVoiceTTSClient, '_read_json', return_value=library) as request:
            self.assertEqual(await main.verify_pi_tts(base, ui), 'cedar')
            self.assertEqual(request.call_count, 1)
        self.assertEqual(ui.state['tts_model'], 'Realtime · cedar')
        for changed in ({'mode':'realtime','voice':'unknown'}, {'mode':'other'}, 'marin'):
            with self.subTest(changed=changed), patch.object(CosyVoiceTTSClient, '_read_json',
                    return_value={**library, 'preference':changed}):
                self.assertIsNone(await main.verify_pi_tts(base, UI()))

    async def test_saved_custom_and_unset_selection_preserve_expected_qwen_output(self):
        base = CosyVoiceTTSClient('https://example.invalid/users/fixture/inference/tts',
                                  api_key='fixture', tts_model='qwen-1.7b')
        library = dict(selection=None, preference={'mode':'custom','tts_model':'qwen-1.7b',
                                                     'revision':3,'voice_id':'a'*32})
        with patch.object(CosyVoiceTTSClient, '_read_json', return_value=library):
            voice = await base.with_account_voice()
        self.assertEqual((voice.tts_model, voice.custom_voice_id, voice.custom_voice_revision),
                         ('qwen-1.7b','a'*32,3))
        with patch.object(CosyVoiceTTSClient, '_read_json', return_value={**library,'preference':None}):
            self.assertEqual(await voice.with_account_voice(), base)
    async def test_account_voice_is_pinned_for_the_session_over_both_qwen_models(self):
        public = 'https://example.invalid/users/fixture/inference/tts'
        base = CosyVoiceTTSClient(public, api_key='test-only', tts_model='qwen-1.7b')
        voice_id = 'a' * 32
        selection = dict(voice_id=voice_id, revision=2, tts_model='qwen-0.6b')
        pcm = io.BytesIO(b'\x12\x34')
        pcm.headers = {'X-Sample-Rate':'24000', 'X-TTS-Model':'qwen-1.7b',
                       'X-Voice-ID':voice_id, 'X-Voice-Revision':'2'}
        replies = [io.BytesIO(json.dumps({'selection':selection}).encode()), io.BytesIO(b'{"status":"ready"}'),
                   pcm, io.BytesIO(b'{"selection":null}')]
        with patch('tts_client.urlopen', side_effect=replies) as send:
            selected = await base.with_account_voice()
            await selected.verify()
            self.assertEqual(b''.join([chunk async for chunk in selected.stream_pcm('시험')]), b'\x12\x34')
            cleared = await selected.with_account_voice()
        get_list, health, synth, _ = [call.args[0] for call in send.call_args_list]
        self.assertEqual(get_list.full_url, 'https://example.invalid/users/fixture/voices')
        self.assertEqual(get_list.get_header('X-api-key'), 'test-only')
        self.assertIn('custom_voice_revision=2', health.full_url)
        self.assertIn('custom_voice_id=' + voice_id, health.full_url)
        self.assertIn('tts_model=qwen-1.7b', health.full_url)
        self.assertEqual(json.loads(synth.data), {'text':'시험', 'character_id':'study', 'tts_model':'qwen-1.7b',
                                                 'custom_voice_id':voice_id, 'custom_voice_revision':2})
        self.assertEqual(cleared, base)

    async def test_selected_voice_never_plays_unacknowledged_or_stale_pcm(self):
        voice_id = 'a' * 32
        selected = CosyVoiceTTSClient('https://example.invalid/users/me/inference/tts', api_key='fixture',
                                      tts_model='qwen-1.7b', custom_voice_id=voice_id, custom_voice_revision=2)
        for headers in ({}, {'X-Voice-ID':voice_id}, {'X-Voice-ID':voice_id,'X-Voice-Revision':'1'},
                        {'X-Voice-ID':'b'*32,'X-Voice-Revision':'2'}):
            response = io.BytesIO(b'\x01\x00')
            response.headers = {'X-Sample-Rate':'24000','X-TTS-Model':'qwen-1.7b', **headers}
            with self.subTest(headers=headers), patch('tts_client.urlopen', return_value=response):
                with self.assertRaises(TTSModelMismatchError):
                    await anext(selected.stream_pcm('시험'))
                self.assertTrue(response.closed)

    async def test_invalid_account_voice_never_falls_back_and_unscoped_tts_skips_lookup(self):
        client = CosyVoiceTTSClient('https://example.invalid/users/me/inference/tts', api_key='fixture', tts_model='qwen-1.7b')
        for library in ({}, {'selection':{}}, {'selection':{'voice_id':'a'*32, 'revision':True, 'tts_model':'qwen-1.7b'}}):
            ui = UI()
            with self.subTest(library=library), patch('tts_client.urlopen', return_value=io.BytesIO(json.dumps(library).encode())) as send:
                self.assertIsNone(await main.verify_pi_tts(client, ui))
                self.assertEqual(ui.state['tts_status'], '연결 실패')
                self.assertEqual(send.call_count, 1)
        local = CosyVoiceTTSClient('http://localhost:18766')
        with patch('tts_client.urlopen') as send:
            self.assertIs(await local.with_account_voice(), local)
            send.assert_not_called()

    async def test_qwen_selection_is_sent_and_wrong_model_never_yields_audio(self):
        for model_header in (None, 'cosyvoice', 'qwen-0.6b'):
            response = io.BytesIO(b'\x01\x00' * 240)
            response.headers = {'X-Sample-Rate': '24000'}
            if model_header:
                response.headers['X-TTS-Model'] = model_header
            client = CosyVoiceTTSClient('https://example.invalid/tts', tts_model='qwen-1.7b')
            with self.subTest(model_header=model_header), patch('tts_client.urlopen', return_value=response) as request:
                with self.assertRaises(TTSModelMismatchError):
                    _ = [chunk async for chunk in client.stream_pcm('시험')]
                payload = json.loads(request.call_args.args[0].data)
                self.assertEqual(payload['tts_model'], 'qwen-1.7b')
                self.assertTrue(response.closed)

    async def test_matching_qwen_response_preserves_last_pcm_chunk(self):
        pcm = b'\x01\x00' * 5000
        response = io.BytesIO(pcm)
        response.headers = {'X-Sample-Rate': '24000', 'X-TTS-Model': 'qwen-1.7b'}
        client = CosyVoiceTTSClient('https://example.invalid/tts', tts_model='qwen-1.7b')
        with patch('tts_client.urlopen', return_value=response):
            chunks = [chunk async for chunk in client.stream_pcm('시험')]
        self.assertEqual(b''.join(chunks), pcm)
        self.assertTrue(response.closed)

    async def test_service_outage_stays_visible_and_next_check_can_recover(self):
        client = SimpleNamespace(tts_model='qwen-1.7b', verify=AsyncMock(side_effect=[RuntimeError('offline'), {}]))
        client.with_account_voice = AsyncMock(return_value=client)
        ui = UI()
        self.assertFalse(await main.verify_pi_tts(client, ui))
        self.assertEqual(ui.state['tts_status'], '연결 실패')
        self.assertTrue(await main.verify_pi_tts(client, ui))
        self.assertEqual(ui.state['tts_status'], '서버 연결됨')


class PiMemoryBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_or_invalid_memory_never_starts_with_empty_context(self):
        for value in (None, {}, {'text': ''}, {'text': '  '}, {'text': 1}):
            client = SimpleNamespace(enabled=True, get_memory_pack=AsyncMock(return_value=value))
            with self.subTest(value=value), self.assertRaises(MemoryContextUnavailable):
                await main.load_session_memory(client, UI(), required=True)
        with self.assertRaises(MemoryContextUnavailable):
            await main.load_session_memory(SimpleNamespace(enabled=False), UI(), required=True)

    async def test_unexpected_failure_also_blocks_context_fallback(self):
        client = SimpleNamespace(enabled=True, get_memory_pack=AsyncMock(side_effect=OSError('offline')))
        with self.assertRaises(MemoryContextUnavailable):
            await main.load_session_memory(client, UI(), required=True)

    async def test_pc_none_and_generic_failure_fallback_are_preserved(self):
        for outcome in (None, OSError('offline')):
            method = AsyncMock(side_effect=outcome) if isinstance(outcome, Exception) else AsyncMock(return_value=None)
            ui = UI()
            result = await main.load_session_memory(SimpleNamespace(enabled=True, get_memory_pack=method),
                                                    ui, required=False)
            self.assertIsNone(result)
            self.assertIn('기본 대화', ui.state['notice'])
        client = SimpleNamespace(enabled=True, get_memory_pack=AsyncMock(side_effect=MemoryContextUnavailable('P5')))
        with self.assertRaises(MemoryContextUnavailable):
            await main.load_session_memory(client, UI(), required=False)

    def test_p5_waiting_busy_and_raw_saved_are_not_consolidation_success(self):
        for status in ('waiting', 'saved', 'busy'):
            saved = dict(session_id='test', memory_queue=dict(enqueued=True),
                         extract_result=dict(status=status, pending_count=3))
            self.assertEqual(main.memory_save_status(saved), (status, 3))
        self.assertEqual(main.memory_save_status(dict(session_id='test', memory_queue=dict(enqueued=False))),
                         ('raw_saved', None))
        for saved in (None, {}, dict(session_id='test'),
                      dict(session_id='test', memory_queue=dict(enqueued=True)),
                      dict(session_id='test', memory_queue=dict(enqueued=True),
                           extract_result=dict(status='saved', pending_count=True))):
            with self.subTest(saved=saved), self.assertRaises(ValueError):
                main.memory_save_status(saved)

    async def test_storage_preference_is_captured_before_conversation(self):
        for enabled_at_start, automatic, native in itertools.product((True, False), repeat=3):
            ui = UI(enabled_at_start)
            profile = SimpleNamespace(aec_enabled=False, barge_in_enabled=False,
                wake_engine='sherpa', wake_phrases=('진석',), voice='marin', instructions='fallback',
                language='ko', transcription_prompt='', vad_threshold=.75,
                vad_prefix_padding_ms=300, vad_silence_duration_ms=500, sample_rate=24000,
                chunk_ms=40, input_device='default', output_device='default', awake_idle_seconds=30)
            cfg = SimpleNamespace(profile_name='pi', profile_path='test', profile=profile,
                output_mode='cosyvoice_tts', tts_barge_in_enabled=False, tts_model='qwen-1.7b',
                tts_max_chars=180, memory_server_url='https://example.invalid', memory_user_id='test',
                memory_api_key='test', api_key='test', model='test', transcribe_model='test', reasoning_effort='low')
            memory = SimpleNamespace(enabled=True, verify=AsyncMock(return_value=True),
                get_memory_pack=AsyncMock(return_value={'text': '공통 기억'}),
                save_session=AsyncMock(return_value=dict(session_id='test', memory_queue=dict(enqueued=True),
                    extract_result=dict(status='waiting', pending_count=1))))
            selected_tts = SimpleNamespace(tts_model='qwen-1.7b', verify=AsyncMock(return_value={}))
            tts = SimpleNamespace(tts_model='qwen-1.7b',
                with_account_voice=AsyncMock(side_effect=[selected_tts, 'cedar' if native else selected_tts]))
            wake = SimpleNamespace(close=Mock())
            scene = SimpleNamespace(close=AsyncMock())
            shared_camera = Mock()
            offer = object()
            runtime = SimpleNamespace(start=Mock(), close=AsyncMock(), speak=True, pending=offer)
            runtime_class = Mock(from_env=Mock(return_value=runtime))

            async def conversation(*args, **kwargs):
                self.assertIs(kwargs['tts_client'], None if native else selected_tts)
                self.assertIs(kwargs['gesture_input'], shared_camera if automatic else None)
                self.assertEqual(kwargs['shared_gesture'], automatic)
                self.assertIs(kwargs['notification'], offer if automatic else None)
                if automatic:
                    shared_camera.set_hand_enabled.assert_called_with(True)
                ui.state['memory_enabled'] = not enabled_at_start
                return 'exit', [{'role': 'user', 'text': '시험'}], None, None

            with self.subTest(enabled_at_start=enabled_at_start, automatic=automatic), \
                    patch.dict(os.environ, {'MINDMATE_PROACTIVE_ENABLED': str(automatic).lower()}), \
                    patch.object(main.CosyVoiceTTSClient, 'from_config', return_value=tts), \
                    patch.object(main, 'MemoryServerClient', return_value=memory), \
                    patch.object(main, 'set_memory_server_config'), \
                    patch.object(main, 'create_wakeword_detector', return_value=wake), \
                    patch.dict(sys.modules, {'pi_scene': SimpleNamespace(PiSceneAnalysis=Mock(return_value=scene)),
                        'proactive.pi_runtime': SimpleNamespace(PiProactiveRuntime=runtime_class)}), \
                    patch.object(main, 'wait_for_wake', new=AsyncMock(return_value='__proactive__' if automatic else '진석')) as wait, \
                    patch.object(main, 'build_instructions', return_value=('instructions', None)), \
                    patch.object(main, 'write_realtime_prompt_log', return_value=None), \
                    patch.object(main, 'RealtimeClient') as realtime, patch.object(main, 'SoundDeviceAudioIO'), \
                    patch.object(main.GestureInput, 'from_env', return_value=shared_camera if automatic else None) as camera_factory, \
                    patch.object(main, 'run_console_session', side_effect=conversation):
                await main._run(cfg, ui)
            self.assertEqual(memory.save_session.await_count, int(enabled_at_start))
            self.assertEqual(tts.with_account_voice.await_count, 2)
            options = realtime.call_args.args[0]
            self.assertEqual((options.voice, options.output_modality),
                             ('cedar', 'audio') if native else ('marin', 'text'))
            memory.get_memory_pack.assert_awaited_once()
            self.assertEqual(ui.state['memory_status'], 'waiting' if enabled_at_start else 'disabled')
            if automatic:
                runtime_class.from_env.assert_called_once_with(cfg, shared_camera, ui)
                camera_factory.assert_called_once_with(profile_name='pi', controllable=True, hand_enabled=False)
                self.assertIsNone(wait.call_args.kwargs['scene'])
                runtime.start.assert_called_once()
                runtime.close.assert_awaited_once()
                self.assertIsNone(runtime.pending)
                scene.close.assert_not_awaited()
            else:
                scene.close.assert_awaited_once()
            wake.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
