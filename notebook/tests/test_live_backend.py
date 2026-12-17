"""Notebook mode and memory integration with mocked transports and devices."""
import asyncio
from dataclasses import replace
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pc_test_app.backend import Desk
from pc_test_app.voice_library import VoiceLibraryError
from memory_server_client import MemoryContextUnavailable

TURNS = [{'role': 'user', 'text': ' 원문\n유지 '}, {'role': 'assistant', 'text': '답변.'}]


class LiveModeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.desk = Desk(session_runner=AsyncMock())
        self.desk.diagnostic = True
        self.addAsyncCleanup(self.desk.close)

    async def mode(self, value):
        await self.desk.command({'type': 'conversation_mode', 'mode': value})

    async def test_notebook_selector_preserves_realtime_voice_and_analysis(self):
        desk = self.desk
        selection = {'voice_id': 'a' * 32, 'revision': 3, 'tts_model': 'qwen-0.6b'}
        desk.voice_selection = dict(selection)
        before = desk.analysis.snapshot()
        self.assertEqual(desk.snapshot()['conversation_model'], 'gpt-realtime-2.1')
        await self.mode('live')
        state = desk.snapshot()
        self.assertEqual(state['conversation_schema'], 2)
        self.assertEqual(state['conversation_model'], 'gpt-live-1.1')
        self.assertEqual(state['live_voice'], 'noeul')
        self.assertEqual(desk.voice_selection, selection)
        self.assertEqual(desk.output, 'realtime_audio')
        self.assertEqual(desk.voice_profile('realtime')['kind'], 'cloned_tts')
        self.assertEqual(desk.analysis.snapshot(), before)
        await self.mode('realtime')
        self.assertEqual(desk.voice_selection, selection)
        self.assertEqual(desk.output, 'cosyvoice_tts')

    async def test_mode_guard_busy_pending_invalid_non_notebook(self):
        for attr in ('stopping', 'voice_operation'):
            setattr(self.desk, attr, True)
            with self.assertRaises(ValueError): await self.mode('live')
            setattr(self.desk, attr, False)
        self.desk._manual_start_requests = 1
        with self.assertRaises(ValueError): await self.mode('live')
        self.desk._manual_start_requests = 0
        for value in ('connecting', 'closing', 'saving'):
            self.desk.ui.update(mode=value)
            with self.assertRaises(ValueError): await self.mode('live')
        self.desk.ui.update(mode='idle')
        with self.assertRaises(ValueError): await self.mode('unknown')
        with self.assertRaises(ValueError):
            await self.desk.command({'type': 'conversation_mode', 'mode': 'live', 'model': 'other'})
        self.desk.diagnostic = False
        with self.assertRaises(ValueError): await self.mode('live')

    async def test_live_start_does_not_query_or_require_personal_voice(self):
        self.desk.voice_library = Mock()
        self.desk.voice_sync = 'error'
        self.desk.voice_request = AsyncMock(side_effect=AssertionError('No TTS query'))
        await self.mode('live')
        await self.desk.command({'type': 'start'})
        await self.desk.session_task
        self.desk.voice_request.assert_not_awaited()
        self.desk._session_runner.assert_awaited_once()

    async def test_realtime_start_keeps_voice_check(self):
        self.desk.voice_library = Mock()
        self.desk.voice_request = AsyncMock()
        await self.desk.command({'type': 'start'})
        await self.desk.session_task
        self.desk.voice_request.assert_awaited_once_with('list')

    async def test_live_voice_mutations_rejected_but_saved_output_preserved(self):
        await self.mode('live')
        self.desk.voice_library = Mock()
        for operation in ('upload', 'transcript', 'select', 'delete'):
            with self.assertRaises(VoiceLibraryError): await self.desk.voice_request(operation)
        with self.assertRaises(ValueError):
            await self.desk.command({'type': 'tts_model', 'model': 'cosyvoice'})
        with self.assertRaises(ValueError):
            await self.desk.command({'type': 'options', 'output': 'cosyvoice_tts'})
        await self.desk.command({'type': 'options', 'output': 'realtime_audio', 'save_raw': True})
        self.assertTrue(self.desk.save_raw)

    async def test_automatic_notification_remains_realtime(self):
        await self.mode('live')
        observed = []
        async def run(desk): observed.append(desk._session_mode)
        self.desk._session_runner = run
        self.desk.diagnostic = False
        self.assertTrue(self.desk.start_session(notification={'synthetic': True}))
        await self.desk.session_task
        self.assertEqual(observed, ['realtime'])
        self.assertEqual(self.desk.conversation_mode, 'live')


class LiveMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from config import load_config
        with patch('config.resolve_assistant_profile_path', return_value=(
                'pc', Path(__file__).resolve().parents[1] / 'settings/assistant_profile.pc.example.json')), \
             patch.dict('os.environ', {'OPENAI_API_KEY': 'synthetic', 'MINDMATE_PROFILE': 'pc'}):
            config = replace(load_config(), memory_api_key='synthetic',
                             memory_server_url='https://example.invalid', memory_user_id='synthetic')
        self.desk = Desk()
        self.desk._config = config
        self.desk.conversation_mode = 'live'
        self.desk.session_started = time.monotonic()
        self.memory = Mock(verify=AsyncMock(return_value=True),
                           get_memory_pack=AsyncMock(return_value={'text': 'synthetic memory'}))
        self.desk.memory = lambda: self.memory
        self.desk.tts = Mock(side_effect=AssertionError('Live must not use TTS'))
        self.audio = self.enterContext(patch('pc_test_app.backend.ObservedAudio'))
        self.run = self.enterContext(patch('live_session.run_live_session', new=AsyncMock(
            return_value=('stop', TURNS, None, None))))
        self.enterContext(patch('tools.set_memory_server_config'))
        self.enterContext(patch('tools.set_default_location'))
        self.desk._save_conversation = AsyncMock()
        self.addAsyncCleanup(self.desk.close)

    async def test_native_live_uses_pc_auth_full_backend_context_and_original_save(self):
        await self.desk._real_session()
        self.desk._save_conversation.assert_not_awaited()
        self.desk.save_raw = True
        await self.desk._real_session()
        self.desk._save_conversation.assert_awaited_once_with(
            self.memory, TURNS, self.desk.memory_operation, self.desk._memory_scope())
        self.desk.tts.assert_not_called()
        self.assertEqual(self.audio.call_args.kwargs['sample_rate'], 24000)
        call = self.run.call_args
        client = call.args[0]
        self.assertEqual(client._options.api_key, 'synthetic')
        self.assertIn('synthetic memory', client._options.backend_instructions)
        self.assertNotIn('synthetic memory', client._options.instructions)
        call.kwargs['on_transcript'](TURNS)
        self.assertEqual([{'role': t['role'], 'text': t['text']} for t in self.desk.transcripts], TURNS)
        self.assertEqual(self.desk.response_latency.snapshot()['recent'], [])
        self.assertIn('Live STOP', self.desk.ui.state['notice'])

    async def test_memory_failure_prevents_audio_and_live(self):
        for value in (None, {}, {'text': ''}):
            self.memory.get_memory_pack.return_value = value
            with self.assertRaises(MemoryContextUnavailable): await self.desk._real_session()
        self.memory.verify.return_value = False
        with self.assertRaises(MemoryContextUnavailable): await self.desk._real_session()
        self.audio.assert_not_called()
        self.run.assert_not_awaited()
        self.desk._save_conversation.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
