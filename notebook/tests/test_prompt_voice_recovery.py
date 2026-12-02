"""Lost acknowledgements stay recoverable without creating another paid request."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pc_test_app.backend import Desk
from pc_test_app.prompt_voice_journal import PromptVoiceJournal
from pc_test_app.voice_library import VoiceLibraryError
from pc_test_app.conversation_voices import ConversationVoices, scope_fingerprint
from tests.test_conversation_voice_backend import synthetic_config

SID = '00000000-0000-4000-8000-000000000001'
REQUEST = dict(request_id=SID, name='Test', prompt=' Synthetic description ')


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'requests.json'
        self.journal = PromptVoiceJournal(self.path, scope='a' * 64)

    def test_no_file_created_before_explicit_creation_and_recovery_is_exact(self):
        self.assertFalse(self.path.exists())
        self.journal.before_create(REQUEST)
        loaded = PromptVoiceJournal(self.path, scope='a' * 64)
        row = loaded.unresolved()[0]
        self.assertEqual({k: row[k] for k in REQUEST}, REQUEST)
        self.assertEqual(row['status'], 'outcome_unknown')
        row['prompt'] = 'mutated'
        self.assertEqual(loaded.unresolved()[0]['prompt'], REQUEST['prompt'])

    def test_same_uuid_payload_conflict_and_atomic_write_failure_preserve_original(self):
        self.journal.before_create(REQUEST)
        before = self.path.read_bytes()
        self.journal.before_create({**REQUEST, 'request_id': SID.replace('-', '')})
        with self.assertRaises(VoiceLibraryError):
            self.journal.before_create({**REQUEST, 'prompt': 'different'})
        with patch('pc_test_app.prompt_voice_journal.os.replace', side_effect=OSError()):
            with self.assertRaises(VoiceLibraryError):
                self.journal.acknowledge([{**self.journal.unresolved()[0], 'status':'failed'}])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(self.journal.unresolved()), 1)
        self.assertEqual(list(self.path.parent.glob('*.tmp')), [])

    def test_acknowledgement_requires_exact_original_text(self):
        original = self.journal.before_create(REQUEST)
        with self.assertRaises(VoiceLibraryError):
            self.journal.acknowledge([{**original, 'prompt': REQUEST['prompt'].strip()}])
        self.assertEqual(len(self.journal.unresolved()), 1)
        self.journal.acknowledge([{**original, 'status': 'creating', 'error': None}])
        self.assertEqual(PromptVoiceJournal(self.path, scope='a' * 64).unresolved()[0]['status'], 'creating')
        self.journal.acknowledge([{**original, 'status': 'failed', 'error': 'voice_creation_rejected'}])
        self.assertEqual(PromptVoiceJournal(self.path, scope='a' * 64).unresolved(), [])

    def test_corrupt_or_other_account_record_never_overwritten(self):
        self.journal.before_create(REQUEST)
        other = PromptVoiceJournal(self.path, scope='b' * 64)
        self.assertTrue(other.load_error)
        before = self.path.read_bytes()
        with self.assertRaises(VoiceLibraryError): other.before_create(REQUEST)
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_text('{invalid', encoding='utf-8')
        corrupt = PromptVoiceJournal(self.path, scope='a' * 64)
        self.assertTrue(corrupt.load_error)
        with self.assertRaises(VoiceLibraryError): corrupt.before_create(REQUEST)
        self.assertEqual(self.path.read_text(), '{invalid')

    def test_local_bound_does_not_discard_unresolved_requests(self):
        for n in range(1, 6):
            self.journal.before_create({**REQUEST, 'request_id': f'00000000-0000-4000-8000-{n:012d}'})
        with self.assertRaises(VoiceLibraryError):
            self.journal.before_create({**REQUEST, 'request_id': '00000000-0000-4000-8000-000000000006'})
        self.assertEqual(len(self.journal.unresolved()), 5)


class RecoveryControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'requests.json'
        self.desk = Desk(session_runner=AsyncMock())
        self.desk.diagnostic = True
        self.desk.ensure_voice_preferences()
        self.desk.conversation_mode = 'live'
        profile = self.desk.voice_profile()
        profile['kind'] = 'prompt'
        self.desk.save_voice_profile('live', profile)
        self.desk.prompt_voice_journal = PromptVoiceJournal(self.path, scope='a' * 64)
        self.client = Mock(create=AsyncMock(side_effect=VoiceLibraryError('prompt_voice_unavailable', 503)),
                           list=AsyncMock(side_effect=VoiceLibraryError('prompt_voice_unavailable', 503)),
                           get_request=AsyncMock(side_effect=VoiceLibraryError('prompt_voice_not_found', 404)))
        self.desk.prompt_voice_client = self.client
        self.addAsyncCleanup(self.desk.close)

    async def test_post_ack_loss_then_reload_and_get_never_reposts(self):
        with self.assertRaises(VoiceLibraryError):
            await self.desk.prompt_voice_request('create', REQUEST)
        self.desk.prompt_voice_journal = PromptVoiceJournal(self.path, scope='a' * 64)
        listing = await self.desk.prompt_voice_request('list')
        self.assertTrue(listing['unavailable'])
        self.assertEqual(listing['requests'][0]['request_id'], SID)
        row = await self.desk.prompt_voice_request('get_request', SID.replace('-', ''))
        self.assertEqual(row['status'], 'outcome_unknown')
        self.client.create.assert_awaited_once_with(REQUEST)
        self.client.get_request.assert_awaited_once_with(SID)
        self.assertIsNone(self.desk.voice_profile('live')['prompt_voice_id'])

    async def test_mismatched_get_cannot_erase_recovery_record(self):
        original = self.desk.prompt_voice_journal.before_create(REQUEST)
        self.client.get_request.side_effect = None
        self.client.get_request.return_value = {**original, 'name': 'Other request'}
        with self.assertRaises(VoiceLibraryError):
            await self.desk.prompt_voice_request('get_request', SID)
        self.assertEqual(len(self.desk.prompt_voice_journal.unresolved()), 1)
        self.assertFalse(self.desk.prompt_voice_busy)

    async def test_successful_get_clears_journal_without_automatic_selection(self):
        row = self.desk.prompt_voice_journal.before_create(REQUEST)
        self.client.get_request.side_effect = None
        self.client.get_request.return_value = {**row, 'status': 'ready', 'voice_id': 'voice_test', 'error': None}
        result = await self.desk.prompt_voice_request('get_request', SID)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(self.desk.prompt_voice_journal.unresolved(), [])
        self.assertIsNone(self.desk.voice_profile('live')['prompt_voice_id'])
        self.client.create.assert_not_awaited()

    async def test_pending_delete_missing_from_list_stays_queryable_until_get_confirms(self):
        row = self.desk.prompt_voice_journal.before_create(REQUEST)
        self.desk.prompt_voice_journal.acknowledge([{**row, 'status':'ready', 'voice_id':'voice_test'}])
        row.update(status='deleting', voice_id='voice_test', error=None)
        self.desk.prompt_voice_records[SID] = row
        profile = self.desk.voice_profile('live')
        profile['prompt_voice_id'] = 'voice_test'
        self.desk.save_voice_profile('live', profile)
        self.client.list.side_effect = None
        self.client.list.return_value = dict(voices=[], requests=[], limits={})
        result = await self.desk.prompt_voice_request('list')
        self.assertEqual(result['voices'][0]['request_id'], SID)
        self.assertTrue(self.desk.prompt_voice_busy)
        self.assertEqual(self.desk.voice_profile('live')['prompt_voice_id'], 'voice_test')
        self.client.get_request.side_effect = None
        self.client.get_request.return_value = {**row, 'status':'deleted'}
        await self.desk.prompt_voice_request('get_request', SID)
        self.assertFalse(self.desk.prompt_voice_busy)
        self.assertIsNone(self.desk.voice_profile('live')['prompt_voice_id'])
        result = await self.desk.prompt_voice_request('list')
        self.assertEqual(result['voices'], [])

    async def test_first_exact_rejection_clears_uuid_and_allows_only_later_explicit_create(self):
        rejected = VoiceLibraryError('prompt_voice_auth_error', 403)
        rejected.provider_not_dispatched = True
        self.client.create.side_effect = rejected
        with self.assertRaises(VoiceLibraryError) as caught:
            await self.desk.prompt_voice_request('create', REQUEST)
        self.assertEqual(caught.exception.creation_outcome, 'not_submitted')
        self.assertEqual(caught.exception.request_id, SID)
        self.assertEqual(self.desk.prompt_voice_journal.unresolved(), [])
        self.assertNotIn(SID, self.desk.prompt_voice_records)
        self.client.create.assert_awaited_once()

    async def test_prior_unknown_after_reload_survives_later_exact_auth_rejection(self):
        row = self.desk.prompt_voice_journal.before_create(REQUEST)
        self.desk.prompt_voice_journal.acknowledge([{**row,'error':'voice_creation_timeout'}])
        self.desk.prompt_voice_journal = PromptVoiceJournal(self.path, scope='a' * 64)
        self.desk.prompt_voice_records = {}
        rejected = VoiceLibraryError('prompt_voice_auth_error', 401)
        rejected.provider_not_dispatched = True
        self.client.create.side_effect = rejected
        with self.assertRaises(VoiceLibraryError) as caught:
            await self.desk.prompt_voice_request('create', REQUEST)
        self.assertFalse(hasattr(caught.exception, 'creation_outcome'))
        self.assertEqual(len(self.desk.prompt_voice_journal.unresolved()), 1)
        self.client.create.assert_awaited_once()

    async def test_restart_pending_creation_restores_queryable_view_without_changing_choices(self):
        directory = Path(self.tmp.name)
        config = synthetic_config()
        scope = scope_fingerprint(config.memory_server_url, config.memory_user_id)
        prefs = ConversationVoices(directory/'conversation-voices.json', scope=scope)
        profile = prefs.profile('live')
        profile['kind'] = 'prompt'
        prefs.save('live', profile)
        before = (directory/'conversation-voices.json').read_bytes()
        journal = PromptVoiceJournal(directory/'prompt-voice-requests.json', scope=scope)
        row = journal.before_create(REQUEST)
        journal.acknowledge([{**row, 'status':'creating', 'error':None}])
        self.desk.conversation_mode = 'realtime'
        self.desk.prompt_voice_records = {}
        self.desk._config = config
        self.desk.configure_conversation_voices(directory)
        self.assertEqual(self.desk.conversation_mode, 'live')
        self.assertTrue(self.desk.prompt_voice_busy)
        self.assertEqual((directory/'conversation-voices.json').read_bytes(), before)
        self.client.get_request.side_effect = None
        self.client.get_request.return_value = {**row, 'status':'ready', 'voice_id':'voice_test', 'error':None}
        self.desk.prompt_voice_client = self.client
        await self.desk.prompt_voice_request('get_request', SID)
        self.assertFalse(self.desk.prompt_voice_busy)
        self.assertIsNone(self.desk.voice_profile('live')['prompt_voice_id'])


if __name__ == '__main__':
    unittest.main()
