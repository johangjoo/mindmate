"""Strict preference storage and migration tests; temporary files only."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pc_test_app import conversation_voices as voices


SCOPE = voices.scope_fingerprint('https://relay.example', 'synthetic-user')
SELECTION = dict(voice_id='a' * 32, revision=3, tts_model='qwen-0.6b')


class ScopeTests(unittest.TestCase):
    def test_normalization_and_account_separation_without_key(self):
        self.assertEqual(SCOPE, voices.scope_fingerprint('HTTPS://RELAY.EXAMPLE:443/', 'synthetic-user'))
        self.assertNotEqual(SCOPE, voices.scope_fingerprint('https://relay.example', 'Synthetic-user'))
        self.assertNotEqual(SCOPE, voices.scope_fingerprint('https://other.example', 'synthetic-user'))
        self.assertEqual(len(SCOPE), 64)
        self.assertEqual(voices.scope_fingerprint('http://[::1]:80/', 'u'),
                         voices.scope_fingerprint('http://[::1]', 'u'))
        # API key is deliberately absent from this function's interface.
        with self.assertRaises(TypeError):
            voices.scope_fingerprint('https://relay.example', 'synthetic-user', 'secret')

    def test_invalid_scope_never_echoes_inputs(self):
        for base in ('https://user:secret@relay.example', 'https://relay.example?key=secret',
                     'https://relay.example#secret', 'https://relay.example\n', 'file:///secret',
                     'https://relay.example:bad', 'https://relay.example\\secret'):
            with self.subTest(base=base), self.assertRaisesRegex(ValueError, '^invalid_voice_scope$'):
                voices.scope_fingerprint(base, 'u')
        for user in ('', ' u ', None, 'u\n'):
            with self.subTest(user=user), self.assertRaisesRegex(ValueError, '^invalid_voice_scope$'):
                voices.scope_fingerprint('https://relay.example', user)


class ConversationVoicesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'preferences' / 'conversation-voices.json'
        self.store = voices.ConversationVoices(self.path, scope=SCOPE,
            realtime_output='cosyvoice_tts', realtime_voice='echo', tts_model='qwen-1.7b')

    def reopen(self, **kwargs):
        return voices.ConversationVoices(self.path, scope=kwargs.pop('scope', SCOPE), **kwargs)

    def persist_default(self):
        self.store.save('realtime', self.store.profile('realtime'))
        return self.path.read_bytes()

    def test_construct_missing_file_reads_only_preserves_legacy_defaults(self):
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.parent.exists())
        self.assertEqual(self.store.profile('realtime'), dict(kind='cloned_tts', builtin_voice='echo',
            tts_model='qwen-1.7b', selection=None))
        self.assertEqual(self.store.profile('live'), dict(kind='builtin', builtin_voice='noeul',
            prompt_voice_id=None, tts_model='qwen-1.7b', selection=None))
        self.assertEqual(self.store.legacy_migrated, {'realtime': False, 'live': False})
        builtin = voices.ConversationVoices(scope=SCOPE, realtime_output='realtime_audio', realtime_voice='cedar')
        self.assertEqual(builtin.profile('realtime')['kind'], 'builtin')
        self.assertFalse(self.store.load_error)

    def test_independent_save_roundtrip_and_snapshot_copy(self):
        live = self.store.profile('live')
        live['kind'], live['builtin_voice'] = 'prompt', 'marin'
        returned = self.store.save('live', live)
        live['builtin_voice'] = 'noeul'
        returned['builtin_voice'] = 'noeul'
        snapshot = self.store.snapshot()
        snapshot['realtime']['kind'] = 'builtin'
        self.assertEqual(self.store.profile('live')['builtin_voice'], 'marin')
        self.assertEqual(self.store.profile('realtime')['kind'], 'cloned_tts')
        loaded = self.reopen()
        self.assertEqual(loaded.snapshot(), self.store.snapshot())
        self.assertFalse(loaded.load_error)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path})

    def test_serialized_document_has_only_scope_hash_no_account_or_key(self):
        raw = self.persist_default().decode('utf-8')
        value = json.loads(raw)
        self.assertEqual(set(value), {'schema', 'scope_sha256', 'profiles', 'legacy_migrated'})
        for secret in ('relay.example', 'synthetic-user', 'api_key', 'instructions', 'transcript'):
            self.assertNotIn(secret, raw)
        self.assertEqual(value['scope_sha256'], SCOPE)

    def test_unknown_library_does_not_create_or_finish_migration(self):
        # Failed/unavailable list requests deliberately do not invoke migration.
        self.assertFalse(self.path.exists())
        updated = self.store.profile('live')
        updated.update(kind='prompt')
        self.store.save('live', updated)
        self.assertEqual(self.store.legacy_migrated, {'realtime': False, 'live': False})
        self.assertIsNone(self.store.profile('live')['selection'])

    def test_successful_first_migration_pins_both_without_changing_kind_or_builtin(self):
        live = self.store.profile('live')
        live.update(kind='prompt', builtin_voice='marin', prompt_voice_id='voice_synthetic')
        self.store.save('live', live)
        selected = deepcopy(SELECTION)
        self.assertTrue(self.store.migrate_legacy_selection(selected))
        selected['voice_id'] = 'b' * 32
        for mode in voices.MODES:
            self.assertEqual(self.store.profile(mode)['selection'], SELECTION)
            self.assertEqual(self.store.profile(mode)['tts_model'], 'qwen-0.6b')
        self.assertEqual(self.store.profile('live')['kind'], 'prompt')
        self.assertEqual(self.store.profile('live')['builtin_voice'], 'marin')
        self.assertEqual(self.store.profile('live')['prompt_voice_id'], 'voice_synthetic')
        self.assertEqual(self.store.profile('realtime')['kind'], 'cloned_tts')
        self.assertEqual(self.store.profile('realtime')['builtin_voice'], 'echo')
        old = self.path.read_bytes()
        self.assertFalse(self.store.migrate_legacy_selection(None))
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(self.reopen().legacy_migrated, {'realtime': True, 'live': True})

    def test_confirmed_null_is_not_an_unknown_result(self):
        self.assertTrue(self.store.migrate_legacy_selection(None))
        self.assertEqual(self.store.legacy_migrated, {'realtime': True, 'live': True})
        self.assertIsNone(self.store.profile('realtime')['selection'])
        self.assertEqual(self.store.profile('realtime')['tts_model'], 'qwen-1.7b')
        self.assertFalse(self.store.migrate_legacy_selection(SELECTION))

    def test_explicit_selection_or_default_return_protects_only_that_model(self):
        chosen = self.store.profile('live')
        chosen.update(tts_model='cosyvoice', selection=None)
        self.store.save('live', chosen, pin_selection=True)
        self.store.migrate_legacy_selection(SELECTION)
        self.assertEqual(self.store.profile('live'), chosen)
        self.assertEqual(self.store.profile('realtime')['selection'], SELECTION)

    def test_clone_profiles_and_nested_selections_are_independent(self):
        self.store.migrate_legacy_selection(SELECTION)
        chosen = self.store.profile('live')
        chosen.update(kind='cloned_tts', tts_model='qwen-1.7b')
        chosen['selection']['tts_model'] = 'qwen-1.7b'
        chosen['selection']['revision'] = 4
        self.store.save('live', chosen, pin_selection=True)
        self.assertEqual(self.store.profile('realtime')['selection'], SELECTION)
        copied = self.store.profile('live')
        copied['selection']['revision'] = 99
        self.assertEqual(self.store.profile('live')['selection']['revision'], 4)

    def test_all_realtime_official_builtin_voices_validate(self):
        self.assertEqual(len(voices.REALTIME_BUILTIN_VOICES), 10)
        profile = self.store.profile('realtime')
        for voice in voices.REALTIME_BUILTIN_VOICES:
            with self.subTest(voice=voice):
                self.assertEqual(voices.validate_profile('realtime', dict(profile, builtin_voice=voice))['builtin_voice'], voice)

    def test_exact_profile_fields_kinds_models_and_selection(self):
        original = self.store.snapshot()
        profile = self.store.profile('realtime')
        invalid = [dict(profile, extra='bad'), dict(profile, kind='prompt'), dict(profile, kind=True),
            dict(profile, builtin_voice='noeul'), dict(profile, tts_model='unknown'),
            dict(profile, selection=SELECTION),
            dict(profile, selection=dict(SELECTION, revision=True)),
            dict(profile, selection=dict(SELECTION, voice_id='not-an-id'))]
        missing = dict(profile)
        missing.pop('selection')
        invalid.append(missing)
        for candidate in invalid:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                self.store.save('realtime', candidate)
        with self.assertRaises(ValueError):
            self.store.save('other', profile)
        with self.assertRaises(ValueError):
            self.store.save('realtime', profile, pin_selection=1)
        self.assertEqual(self.store.snapshot(), original)
        self.assertFalse(self.path.exists())

    def test_prompt_none_or_account_scoped_provider_id_can_be_stored(self):
        profile = self.store.profile('live')
        self.store.save('live', dict(profile, kind='prompt', prompt_voice_id=None))
        selected = dict(profile, kind='prompt', prompt_voice_id='voice_synthetic')
        self.store.save('live', selected)
        self.assertEqual(self.reopen().profile('live'), selected)
        for identifier in ('', ' ', 'id\nsecret', 'voice_', 'voice_한글', 'voice_x/y',
                           'voice_' + 'x' * 241, {}, True):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.store.save('live', dict(profile, kind='prompt', prompt_voice_id=identifier))
        self.store.save('live', dict(profile, kind='prompt', prompt_voice_id='voice_' + 'x' * 240))
        self.assertEqual(self.reopen().profile('live')['prompt_voice_id'], 'voice_' + 'x' * 240)

    def test_live_builtin_list_uses_the_same_relay_contract_as_transport(self):
        from src.live_client import LIVE_BUILTIN_VOICES
        self.assertIs(voices.LIVE_BUILTIN_VOICES, LIVE_BUILTIN_VOICES)
        self.assertEqual(len(LIVE_BUILTIN_VOICES), 38)
        profile = self.store.profile('live')
        for voice in LIVE_BUILTIN_VOICES:
            with self.subTest(voice=voice):
                self.assertEqual(voices.validate_profile('live', dict(profile, builtin_voice=voice))['builtin_voice'], voice)

    def test_replace_failure_preserves_disk_memory_and_migration(self):
        before = self.persist_default()
        snapshot = self.store.snapshot()
        candidate = dict(self.store.profile('live'), builtin_voice='marin')
        with patch.object(voices.os, 'replace', side_effect=OSError('private details')):
            with self.assertRaisesRegex(ValueError, '^voice_preferences_save_failed$'):
                self.store.save('live', candidate, pin_selection=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.snapshot(), snapshot)
        self.assertEqual(self.store.legacy_migrated, {'realtime': False, 'live': False})
        self.assertTrue(self.store.save_error)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path})
        self.store.save('live', candidate)
        self.assertFalse(self.store.save_error)

    def test_fsync_failure_preserves_migration_and_does_not_leave_tempfile(self):
        before = self.store.snapshot()
        with patch.object(voices.os, 'fsync', side_effect=OSError('private details')):
            with self.assertRaisesRegex(ValueError, '^voice_preferences_save_failed$'):
                self.store.migrate_legacy_selection(SELECTION)
        self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(self.store.legacy_migrated, {'realtime': False, 'live': False})
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_wrong_scope_never_loads_selection_or_rewrites_file(self):
        self.store.migrate_legacy_selection(SELECTION)
        before = self.path.read_bytes()
        other = self.reopen(scope=voices.scope_fingerprint('https://relay.example', 'different-user'))
        self.assertTrue(other.load_error)
        self.assertTrue(other.scope_mismatch)
        self.assertIsNone(other.profile('realtime')['selection'])
        self.assertEqual(other.legacy_migrated, {'realtime': False, 'live': False})
        self.assertFalse(other.migrate_legacy_selection(SELECTION))
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_file_blocks_automatic_migration_until_explicit_save(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'corrupt synthetic preferences')
        store = self.reopen()
        self.assertFalse(store.migrate_legacy_selection(SELECTION))
        self.assertEqual(self.path.read_bytes(), b'corrupt synthetic preferences')
        self.assertTrue(store.load_error)
        store.save('realtime', store.profile('realtime'))
        self.assertFalse(store.load_error)
        self.assertTrue(store.migrate_legacy_selection(SELECTION))

    def test_deleted_clone_clears_both_profiles_in_one_atomic_write(self):
        self.store.migrate_legacy_selection(SELECTION)
        before = self.store.snapshot()
        with patch.object(voices.os, 'replace', wraps=voices.os.replace) as replace:
            self.assertTrue(self.store.clear_deleted_selection(SELECTION['voice_id']))
        replace.assert_called_once()
        for mode in voices.MODES:
            self.assertEqual(self.store.profile(mode), dict(before[mode], selection=None))
            self.assertTrue(self.store.legacy_migrated[mode])
        self.assertFalse(self.store.clear_deleted_selection(SELECTION['voice_id']))

    def test_deleted_clone_does_not_clear_other_model_selection(self):
        self.store.migrate_legacy_selection(SELECTION)
        other = self.store.profile('live')
        other['selection']['voice_id'] = 'b' * 32
        self.store.save('live', other, pin_selection=True)
        self.store.clear_deleted_selection(SELECTION['voice_id'])
        self.assertIsNone(self.store.profile('realtime')['selection'])
        self.assertEqual(self.store.profile('live'), other)

    def test_deleted_clone_write_failure_leaves_both_profiles_and_disk_unchanged(self):
        self.store.migrate_legacy_selection(SELECTION)
        before, raw = self.store.snapshot(), self.path.read_bytes()
        with patch.object(voices.os, 'replace', side_effect=OSError('failure')):
            with self.assertRaisesRegex(ValueError, '^voice_preferences_save_failed$'):
                self.store.clear_deleted_selection(SELECTION['voice_id'])
        self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_no_deleted_clone_match_or_wrong_scope_never_writes(self):
        self.assertFalse(self.store.clear_deleted_selection(SELECTION['voice_id']))
        self.assertFalse(self.path.exists())
        with self.assertRaises(ValueError):
            self.store.clear_deleted_selection('invalid')
        self.store.migrate_legacy_selection(SELECTION)
        before = self.path.read_bytes()
        other = self.reopen(scope=voices.scope_fingerprint('https://relay.example', 'different-user'))
        self.assertFalse(other.clear_deleted_selection(SELECTION['voice_id']))
        self.assertEqual(self.path.read_bytes(), before)

    def test_bad_schema_duplicate_nonfinite_and_oversize_load_fail_closed(self):
        source = json.loads(self.persist_default())
        cases = [b'not json', b'\xff', b'{"schema":1,"schema":1}', b'{"schema":NaN}',
                 b' ' * (voices.MAX_SETTINGS_BYTES + 1)]
        for field, value in (('schema', True), ('schema', 2), ('legacy_migrated', {'realtime': 1, 'live': False}),
                             ('scope_sha256', 'invalid'), ('unexpected', 'secret')):
            bad = deepcopy(source)
            bad[field] = value
            cases.append(json.dumps(bad).encode('utf-8'))
        for raw in cases:
            with self.subTest(size=len(raw)):
                self.path.write_bytes(raw)
                loaded = self.reopen()
                self.assertTrue(loaded.load_error)
                self.assertIsNone(loaded.profile('realtime')['selection'])
                self.assertEqual(self.path.read_bytes(), raw)

    def test_write_size_bound_precedes_any_file_or_memory_change(self):
        original = self.store.snapshot()
        with patch.object(voices, 'MAX_SETTINGS_BYTES', 2), self.assertRaisesRegex(ValueError, 'voice_preferences_too_large'):
            self.store.save('live', self.store.profile('live'))
        self.assertEqual(self.store.snapshot(), original)
        self.assertFalse(self.path.exists())

    def test_in_memory_store_uses_identical_validation_without_file(self):
        store = voices.ConversationVoices(scope=SCOPE)
        chosen = dict(store.profile('live'), builtin_voice='marin')
        store.save('live', chosen)
        self.assertEqual(store.profile('live'), chosen)
        self.assertIsNone(store.path)


if __name__ == '__main__':
    unittest.main()
