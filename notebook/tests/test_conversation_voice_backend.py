"""T119 controller routing with in-memory preferences and mocked services only."""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from pc_test_app.backend import Desk
from pc_test_app.conversation_voices import ConversationVoices
from pc_test_app.voice_library import VoiceLibraryError
from tts_client import CosyVoiceTTSClient


REQUEST_ID = '00000000-0000-4000-8000-000000000001'
VOICE_ID = 'voice_synthetic'
CLONE_A = dict(voice_id='a'*32, revision=3, tts_model='qwen-0.6b')
CLONE_B = dict(voice_id='b'*32, revision=5, tts_model='qwen-1.7b')


def prompt_record(status='ready'):
    return dict(request_id=REQUEST_ID, voice_id=None if status in ('creating', 'outcome_unknown', 'failed') else VOICE_ID,
                name='Synthetic voice', prompt='Synthetic test voice.', status=status,
                created_at='2030-01-01T00:00:00+00:00', updated_at='2030-01-01T00:00:00+00:00', error=None)


def clone_listing(selection=None):
    return dict(selection=deepcopy(selection), voices=[dict(voice_id=row['voice_id'], revision=row['revision'],
        status='ready') for row in (CLONE_A, CLONE_B)])


def synthetic_config():
    profile = SimpleNamespace(voice='marin', instructions='Synthetic profile', sample_rate=16000,
        chunk_ms=100, input_device=None, output_device=None, awake_idle_seconds=60,
        aec_enabled=False, barge_in_enabled=False, language='ko', transcription_prompt='',
        vad_threshold=.5, vad_prefix_padding_ms=300, vad_silence_duration_ms=350)
    return SimpleNamespace(profile=profile, memory_server_url='https://relay.example',
        memory_user_id='synthetic-user', memory_api_key='synthetic-key', api_key='unused-direct-key',
        model='gpt-realtime-2.1', transcribe_model='gpt-4o-mini-transcribe', reasoning_effort='low',
        tts_max_chars=180, tts_barge_in_enabled=False, tts_timeout_seconds=90,
        tts_server_url='https://relay.example/users/synthetic-user/inference/tts')


class ConversationVoiceBackendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.desk = Desk(session_runner=AsyncMock())
        self.desk._config = synthetic_config()
        self.desk.config_ready = self.desk.diagnostic = True
        self.desk.conversation_voice_preferences = ConversationVoices(scope='0'*64)
        self.desk.sync_voice_aliases()
        self.library = Mock(list=AsyncMock(return_value=clone_listing()), select=AsyncMock(),
                            delete=AsyncMock(return_value={'selection':None}))
        self.desk.voice_library = self.library
        self.desk.voice_sync = 'ready'
        self.prompt = Mock(list=AsyncMock(return_value={'voices':[prompt_record()], 'requests':[]}),
            create=AsyncMock(return_value=prompt_record('creating')),
            get_request=AsyncMock(return_value=prompt_record()), delete=AsyncMock(return_value=prompt_record('deleted')))
        self.desk.prompt_voice_client = self.prompt
        self.addAsyncCleanup(self.desk.close)

    async def mode(self, mode):
        await self.desk.command(dict(type='conversation_mode', mode=mode))

    async def kind(self, kind):
        await self.desk.command(dict(type='conversation_voice', mode=self.desk.conversation_mode, kind=kind))

    async def test_schema_two_and_voice_schema_one_keep_separate_builtin_choices(self):
        await self.kind('builtin')
        await self.desk.command(dict(type='builtin_voice', mode='realtime', voice='cedar'))
        await self.mode('live')
        await self.desk.command(dict(type='builtin_voice', mode='live', voice='nuri'))
        state = self.desk.snapshot()
        self.assertEqual((state['conversation_schema'], state['conversation_voice_schema']), (2, 1))
        self.assertEqual(len(state['realtime_builtin_voices']), 10)
        self.assertIn('nuri', state['live_builtin_voices'])
        self.assertEqual(state['conversation_voices']['realtime']['builtin_voice'], 'cedar')
        self.assertEqual(state['conversation_voices']['live']['builtin_voice'], 'nuri')
        await self.mode('realtime')
        self.assertEqual(self.desk.voice_profile()['builtin_voice'], 'cedar')
        self.assertEqual(self.desk.output, 'realtime_audio')

    async def test_clone_selection_is_local_per_model_and_never_global_put(self):
        await self.desk.voice_request('select', CLONE_A)
        await self.mode('live')
        await self.kind('cloned_tts')
        await self.desk.voice_request('select', CLONE_B)
        await self.kind('prompt')
        await self.desk.command(dict(type='prompt_voice', voice_id=VOICE_ID))
        await self.kind('builtin')
        await self.kind('cloned_tts')
        self.assertEqual(self.desk.voice_profile('live')['selection'], CLONE_B)
        self.assertEqual(self.desk.voice_profile('live')['prompt_voice_id'], VOICE_ID)
        self.assertEqual(self.desk.voice_profile('realtime')['selection'], CLONE_A)
        self.library.select.assert_not_awaited()
        self.assertEqual(self.library.list.await_count, 2)
        self.assertEqual(self.desk.voice_settings.model, 'cosyvoice')

    async def test_wrong_mode_extra_fields_and_realtime_prompt_kind_do_not_mutate(self):
        before = self.desk.voice_profiles()
        for message in (dict(type='builtin_voice', mode='live', voice='noeul'),
                        dict(type='builtin_voice', mode='realtime', voice='cedar', extra=True),
                        dict(type='conversation_voice', mode='realtime', kind='prompt'),
                        dict(type='builtin_voice', mode='realtime', voice='nuri')):
            with self.subTest(message=message), self.assertRaises(ValueError):
                await self.desk.command(message)
        self.assertEqual(self.desk.voice_profiles(), before)

    async def test_selection_locks_cover_active_pending_checking_and_voice_operations(self):
        command = dict(type='builtin_voice', mode='realtime', voice='cedar')
        before = self.desk.voice_profiles()
        for field in ('stopping', 'voice_operation', 'prompt_voice_busy'):
            with self.subTest(field=field):
                setattr(self.desk, field, True)
                with self.assertRaises(ValueError): await self.desk.command(command)
                setattr(self.desk, field, False)
        self.desk._manual_start_requests = 1
        with self.assertRaises(ValueError): await self.desk.command(command)
        self.desk._manual_start_requests = 0
        for mode in ('connecting', 'closing', 'saving'):
            self.desk.ui.update(mode=mode)
            with self.assertRaises(ValueError): await self.desk.command(command)
        self.desk.ui.update(mode='idle')
        blocked = asyncio.create_task(asyncio.Event().wait())
        self.desk.check_task = blocked
        with self.assertRaises(ValueError): await self.desk.command(command)
        blocked.cancel()
        await asyncio.gather(blocked, return_exceptions=True)
        self.desk.check_task = None
        self.desk.session_task = asyncio.create_task(asyncio.Event().wait())
        with self.assertRaises(ValueError): await self.desk.command(command)
        with self.assertRaises(VoiceLibraryError): await self.desk.voice_request('select', CLONE_A)
        self.assertEqual(self.desk.voice_profiles(), before)

    async def test_first_successful_legacy_get_migrates_once_and_failure_never_pins_null(self):
        prefs = self.desk.conversation_voice_preferences
        self.library.list.side_effect = VoiceLibraryError('voice_unavailable', 503)
        with self.assertRaises(VoiceLibraryError): await self.desk.voice_request('list')
        self.assertEqual(prefs.legacy_migrated, {'realtime':False, 'live':False})
        self.library.list.side_effect = None
        self.library.list.return_value = clone_listing(CLONE_A)
        await self.desk.voice_request('list')
        self.assertEqual(prefs.legacy_migrated, {'realtime':True, 'live':True})
        self.library.list.return_value = clone_listing(CLONE_B)
        result = await self.desk.voice_request('list')
        self.assertEqual(result['selection'], CLONE_A)
        self.assertEqual(self.desk.voice_profile('live')['selection'], CLONE_A)
        self.library.select.assert_not_awaited()

    async def test_explicit_model_pin_survives_other_models_first_legacy_migration(self):
        await self.desk.voice_request('select', CLONE_B)
        self.library.list.return_value = clone_listing(CLONE_A)
        await self.mode('live')
        await self.desk.voice_request('list')
        self.assertEqual(self.desk.voice_profile('realtime')['selection'], CLONE_B)
        self.assertEqual(self.desk.voice_profile('live')['selection'], CLONE_A)

    async def test_prompt_create_and_get_keep_request_id_without_automatic_new_post(self):
        await self.mode('live')
        await self.kind('prompt')
        request = dict(request_id=REQUEST_ID, name='Synthetic voice', prompt='Synthetic test voice.')
        await self.desk.prompt_voice_request('create', request)
        self.assertTrue(self.desk.prompt_voice_busy)
        for message in (dict(type='start'), dict(type='check'),
                        dict(type='conversation_mode', mode='realtime')):
            with self.assertRaises(ValueError): await self.desk.command(message)
        with self.assertRaises(VoiceLibraryError):
            await self.desk.prompt_voice_request('create', request)
        await self.desk.prompt_voice_request('get_request', REQUEST_ID)
        self.assertFalse(self.desk.prompt_voice_busy)
        await self.desk.command(dict(type='prompt_voice', voice_id=VOICE_ID))
        self.assertEqual(self.desk.voice_profile('live')['prompt_voice_id'], VOICE_ID)
        self.prompt.create.assert_awaited_once_with(request)
        self.prompt.get_request.assert_awaited_once_with(REQUEST_ID)
        self.library.select.assert_not_awaited()

    async def test_unknown_prompt_outcome_only_gets_explicit_same_request_without_retry(self):
        await self.mode('live')
        await self.kind('prompt')
        self.prompt.create.return_value = prompt_record('outcome_unknown')
        value = dict(request_id=REQUEST_ID, name='Synthetic voice', prompt='Synthetic test voice.')
        await self.desk.prompt_voice_request('create', value)
        self.prompt.get_request.return_value = prompt_record('failed')
        await self.desk.prompt_voice_request('get_request', REQUEST_ID)
        self.prompt.create.assert_awaited_once_with(value)
        self.prompt.get_request.assert_awaited_once_with(REQUEST_ID)
        self.assertIsNone(self.desk.voice_profile('live')['prompt_voice_id'])

    async def test_prompt_delete_clears_only_selected_prompt_and_preserves_clone_choices(self):
        await self.desk.voice_request('select', CLONE_A)
        await self.mode('live')
        await self.kind('prompt')
        await self.desk.command(dict(type='prompt_voice', voice_id=VOICE_ID))
        realtime = self.desk.voice_profile('realtime')
        await self.desk.prompt_voice_request('delete', VOICE_ID)
        self.assertIsNone(self.desk.voice_profile('live')['prompt_voice_id'])
        self.assertEqual(self.desk.voice_profile('realtime'), realtime)
        self.prompt.delete.assert_awaited_once_with(VOICE_ID)
        self.library.select.assert_not_awaited()

    async def test_prompt_start_requires_ready_selected_record_and_native_start_skips_clone_get(self):
        await self.mode('live')
        await self.kind('prompt')
        with self.assertRaises(ValueError): await self.desk.command(dict(type='start'))
        await self.desk.command(dict(type='prompt_voice', voice_id=VOICE_ID))
        self.prompt.list.return_value = {'voices':[], 'requests':[]}
        with self.assertRaises(ValueError): await self.desk.command(dict(type='start'))
        await self.kind('builtin')
        self.library.list.reset_mock()
        await self.desk.command(dict(type='start'))
        await self.desk.session_task
        self.library.list.assert_not_awaited()
        self.desk._session_runner.assert_awaited_once()

    async def test_session_pin_is_deeply_immutable_during_profile_changes(self):
        await self.desk.voice_request('select', CLONE_A)
        gate, entered = asyncio.Event(), asyncio.Event()
        async def hold(desk):
            entered.set()
            await gate.wait()
        self.desk._session_runner = hold
        self.assertTrue(self.desk.start_session())
        await entered.wait()
        pin = self.desk.session_voice_profile()
        pin['selection']['revision'] = 99
        changed = self.desk.voice_profile('realtime')
        changed['selection'] = deepcopy(CLONE_B)
        changed['tts_model'] = CLONE_B['tts_model']
        self.desk.conversation_voice_preferences.save('realtime', changed)
        self.assertEqual(self.desk.tts_options(), dict(tts_model='qwen-0.6b', custom_voice_id='a'*32, custom_voice_revision=3))
        gate.set()
        await self.desk.session_task
        self.assertIsNone(self.desk._session_voice_profile)

    async def test_notifications_use_realtime_profile_and_wait_for_prompt_creation(self):
        await self.kind('builtin')
        await self.desk.command(dict(type='builtin_voice', mode='realtime', voice='cedar'))
        await self.mode('live')
        self.desk.diagnostic = False
        observed = []
        async def run(desk): observed.append((desk._session_mode, desk.session_voice_profile()))
        self.desk._session_runner = run
        self.desk.prompt_voice_records[REQUEST_ID] = prompt_record('creating')
        self.assertFalse(self.desk.start_session(notification={'synthetic':True}))
        self.desk.prompt_voice_records[REQUEST_ID] = prompt_record()
        self.assertTrue(self.desk.start_session(notification={'synthetic':True}))
        await self.desk.session_task
        self.assertEqual(observed[0][0], 'realtime')
        self.assertEqual(observed[0][1]['builtin_voice'], 'cedar')
        self.assertEqual(self.desk.conversation_mode, 'live')


class ConversationVoiceSessionRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.desk = Desk()
        self.desk._config = synthetic_config()
        self.desk.conversation_voice_preferences = ConversationVoices(scope='0'*64)
        self.desk.session_started = time.monotonic()
        self.desk.memory = Mock(return_value=Mock(verify=AsyncMock(return_value=True),
            get_memory_pack=AsyncMock(return_value={'text':'Synthetic memory context'})))
        self.audio = self.enterContext(patch('pc_test_app.backend.ObservedAudio'))
        self.run_live = self.enterContext(patch('live_session.run_live_session', new=AsyncMock(return_value=('sleep', [], None, None))))
        self.run_rt = self.enterContext(patch('console_session.run_console_session', new=AsyncMock(return_value=('sleep', [], None, None))))
        self.verify = self.enterContext(patch.object(CosyVoiceTTSClient, 'verify', new=AsyncMock(return_value={'status':'ready'})))
        self.enterContext(patch('tools.set_memory_server_config'))
        self.enterContext(patch('tools.set_default_location'))
        self.addAsyncCleanup(self.desk.close)

    def profile(self, mode, **changes):
        value = self.desk.voice_profile(mode)
        value.update(changes)
        self.desk.save_voice_profile(mode, value, pin_selection=True)
        self.desk.conversation_mode = self.desk._session_mode = mode
        self.desk._session_voice_profile = self.desk.voice_profile(mode)
        self.desk.sync_voice_aliases()

    async def test_live_builtin_and_prompt_use_no_tts_and_exact_selected_voice(self):
        for changes, expected in ((dict(kind='builtin', builtin_voice='nuri'), 'nuri'),
                                  (dict(kind='prompt', prompt_voice_id=VOICE_ID), {'id':VOICE_ID})):
            with self.subTest(kind=changes['kind']):
                self.profile('live', **changes)
                await self.desk._real_session()
                args = self.run_live.call_args
                self.assertEqual(args.args[0]._options.voice, expected)
                self.assertIsNone(args.kwargs['tts_client'])
                self.assertEqual(self.audio.call_args.kwargs['sample_rate'], 24000)
        self.verify.assert_not_awaited()
        self.run_rt.assert_not_awaited()

    async def test_live_clone_verifies_only_pinned_tts_and_preserves_sample_rate(self):
        self.profile('live', kind='cloned_tts', tts_model=CLONE_A['tts_model'], selection=deepcopy(CLONE_A))
        changed = self.desk.voice_profile('live')
        changed.update(tts_model=CLONE_B['tts_model'], selection=deepcopy(CLONE_B))
        self.desk.conversation_voice_preferences.save('live', changed)
        await self.desk._real_session()
        self.verify.assert_awaited_once()
        observed = self.run_live.call_args.kwargs['tts_client']
        self.assertTrue(observed.pinned)
        self.assertIs(observed.for_utterance(), observed)
        self.assertEqual(observed.inner.custom_voice_id, CLONE_A['voice_id'])
        self.assertEqual(observed.inner.custom_voice_revision, CLONE_A['revision'])
        self.assertEqual(observed.inner.expected_sample_rate, 24000)
        self.assertEqual(self.desk._config.profile.sample_rate, 16000)
        self.assertEqual(self.run_live.call_args.kwargs['tts_max_chars'], 180)

    async def test_live_tts_verification_failure_prevents_audio_and_session(self):
        self.profile('live', kind='cloned_tts')
        self.verify.side_effect = RuntimeError('synthetic TTS unavailable')
        with self.assertRaises(RuntimeError): await self.desk._real_session()
        self.audio.assert_not_called()
        self.run_live.assert_not_awaited()

    async def test_realtime_builtin_uses_selected_voice_and_clone_uses_text_mode(self):
        self.profile('realtime', kind='builtin', builtin_voice='cedar')
        await self.desk._real_session()
        client = self.run_rt.call_args.args[0]
        self.assertEqual(client._options.voice, 'cedar')
        self.assertEqual(client._options.output_modality, 'audio')
        self.assertIsNone(self.run_rt.call_args.kwargs['tts_client'])
        self.verify.assert_not_awaited()
        self.profile('realtime', kind='cloned_tts', tts_model=CLONE_B['tts_model'], selection=deepcopy(CLONE_B))
        await self.desk._real_session()
        self.assertEqual(self.run_rt.call_args.args[0]._options.output_modality, 'text')
        self.assertEqual(self.run_rt.call_args.kwargs['tts_client'].for_utterance().inner.custom_voice_id, CLONE_B['voice_id'])
        self.verify.assert_awaited_once()
        self.run_live.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
