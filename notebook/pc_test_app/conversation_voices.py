"""Independent, account-scoped voice preferences; no credentials or API calls.

Construction reads only. Existing VoiceSettings and server selection remain owned
by their current callers. First selection migration needs a successful library GET;
an unavailable server must never be represented by a synthetic null selection.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit, urlunsplit

from pc_test_app.voice_library import selection as validate_selection
from pc_test_app.voice_library import voice_id as validate_voice_id
from src.live_client import LIVE_BUILTIN_VOICES, validate_prompt_voice_id
from src.tts_client import validate_tts_model


SCHEMA = 1
MAX_SETTINGS_BYTES = 16 * 1024
MODES = ('realtime', 'live')
REALTIME_BUILTIN_VOICES = ('alloy', 'ash', 'ballad', 'coral', 'echo',
                         'sage', 'shimmer', 'verse', 'marin', 'cedar')


def scope_fingerprint(base_url, user_id):
    """Hash normalized server and exact account ID, independent of key rotation."""
    try:
        if (type(base_url) is not str or not base_url or base_url != base_url.strip()
                or any(ord(c) <= 32 or ord(c) == 127 for c in base_url)
                or any(c in base_url for c in ('?', '#', '\\'))
                or type(user_id) is not str or not user_id or user_id != user_id.strip()
                or len(user_id) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in user_id)):
            raise ValueError
        parsed = urlsplit(base_url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            raise ValueError
        port = parsed.port
        host = parsed.hostname.lower().encode('idna').decode('ascii')
        if ':' in host:
            host = '[' + host + ']'
        if port is not None and not ((parsed.scheme == 'https' and port == 443)
                                     or (parsed.scheme == 'http' and port == 80)):
            host += ':' + str(port)
        normalized = urlunsplit((parsed.scheme, host, parsed.path.rstrip('/'), '', ''))
        value = json.dumps(['mindmate-conversation-voices-v1', normalized, user_id],
                           ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        return hashlib.sha256(value).hexdigest()
    except (ValueError, TypeError, UnicodeError):
        raise ValueError('invalid_voice_scope') from None


def _scope(value):
    if type(value) is not str or re.fullmatch('[0-9a-f]{64}', value) is None:
        raise ValueError('invalid_voice_scope')
    return value


def _mode(value):
    if type(value) is not str or value not in MODES:
        raise ValueError('invalid_conversation_mode')
    return value


def _prompt_id(value):
    # A missing selection is a valid preference; start-time validation is separate.
    return None if value is None else validate_prompt_voice_id(value)


def validate_profile(mode, value):
    """Return an exact isolated profile; never retain unknown/remote fields."""
    mode = _mode(mode)
    fields = {'kind', 'builtin_voice', 'tts_model', 'selection'}
    if mode == 'live':
        fields.add('prompt_voice_id')
    if type(value) is not dict or set(value) != fields:
        raise ValueError('invalid_voice_profile')
    kinds = ('builtin', 'cloned_tts') if mode == 'realtime' else ('builtin', 'prompt', 'cloned_tts')
    voices = REALTIME_BUILTIN_VOICES if mode == 'realtime' else LIVE_BUILTIN_VOICES
    try:
        if (type(value['kind']) is not str or value['kind'] not in kinds
                or type(value['builtin_voice']) is not str or value['builtin_voice'] not in voices):
            raise ValueError
        model = validate_tts_model(value['tts_model'])
        selected = validate_selection(value['selection'])
        if selected is not None and selected['tts_model'] != model:
            raise ValueError
        result = dict(kind=value['kind'], builtin_voice=value['builtin_voice'],
                      tts_model=model, selection=selected)
        if mode == 'live':
            result['prompt_voice_id'] = _prompt_id(value['prompt_voice_id'])
        return result
    except (ValueError, TypeError, KeyError):
        raise ValueError('invalid_voice_profile') from None


def _unique_pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError('invalid_voice_preferences')
        value[key] = item
    return value


def _constant(value):
    raise ValueError('invalid_voice_preferences')


def _validate_document(value):
    if (type(value) is not dict or set(value) != {'schema', 'scope_sha256', 'profiles', 'legacy_migrated'}
            or type(value['schema']) is not int or value['schema'] != SCHEMA
            or type(value['profiles']) is not dict or set(value['profiles']) != set(MODES)
            or type(value['legacy_migrated']) is not dict or set(value['legacy_migrated']) != set(MODES)
            or any(type(value['legacy_migrated'][mode]) is not bool for mode in MODES)):
        raise ValueError('invalid_voice_preferences')
    return dict(schema=SCHEMA, scope_sha256=_scope(value['scope_sha256']),
                profiles={mode: validate_profile(mode, value['profiles'][mode]) for mode in MODES},
                legacy_migrated=dict(value['legacy_migrated']))


class ConversationVoices:
    def __init__(self, path=None, *, scope, realtime_output='cosyvoice_tts',
                 realtime_voice='marin', tts_model='cosyvoice'):
        if realtime_output not in ('cosyvoice_tts', 'realtime_audio'):
            raise ValueError('invalid_realtime_output')
        self.path = Path(path) if path is not None else None
        self.scope = _scope(scope)
        self.load_error = self.save_error = self.scope_mismatch = False
        self._document = _validate_document(dict(schema=SCHEMA, scope_sha256=self.scope,
            profiles={
                'realtime': dict(kind='builtin' if realtime_output == 'realtime_audio' else 'cloned_tts',
                                 builtin_voice=realtime_voice, tts_model=tts_model, selection=None),
                'live': dict(kind='builtin', builtin_voice='noeul', prompt_voice_id=None,
                             tts_model=tts_model, selection=None)},
            legacy_migrated={mode: False for mode in MODES}))
        if self.path is not None:
            self._load()

    def _load(self):
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(MAX_SETTINGS_BYTES + 1)
            if len(raw) > MAX_SETTINGS_BYTES:
                raise ValueError('voice_preferences_too_large')
            value = _validate_document(json.loads(raw.decode('utf-8'),
                object_pairs_hook=_unique_pairs, parse_constant=_constant))
            if value['scope_sha256'] != self.scope:
                self.scope_mismatch = True
                raise ValueError('voice_scope_mismatch')
            self._document = value
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
            self.load_error = True

    def snapshot(self):
        return deepcopy(self._document['profiles'])

    def profile(self, mode):
        return deepcopy(self._document['profiles'][_mode(mode)])

    @property
    def legacy_migrated(self):
        return dict(self._document['legacy_migrated'])

    def save(self, mode, exact_profile, *, pin_selection=False):
        mode = _mode(mode)
        if type(pin_selection) is not bool:
            raise ValueError('invalid_selection_pin')
        candidate = deepcopy(self._document)
        candidate['profiles'][mode] = validate_profile(mode, exact_profile)
        if pin_selection:
            candidate['legacy_migrated'][mode] = True
        self._commit(candidate)
        return self.profile(mode)

    def migrate_legacy_selection(self, selected):
        """Call only with the selection from a successfully validated library GET.

        A confirmed null completes migration. Unknown/unavailable does not call
        this method. Explicit clone choices are independently pinned per model.
        """
        selected = validate_selection(selected)
        if self.load_error or self.scope_mismatch:
            return False
        candidate = deepcopy(self._document)
        changed = False
        for mode in MODES:
            if candidate['legacy_migrated'][mode]:
                continue
            row = candidate['profiles'][mode]
            row['selection'] = deepcopy(selected)
            if selected is not None:
                row['tts_model'] = selected['tts_model']
            candidate['legacy_migrated'][mode] = True
            changed = True
        if changed:
            self._commit(candidate)
        return changed

    def clear_deleted_selection(self, voice_id):
        """After confirmed server deletion, clear both model pins in one write."""
        voice_id = validate_voice_id(voice_id)
        if self.load_error or self.scope_mismatch:
            return False
        candidate = deepcopy(self._document)
        changed = False
        for mode in MODES:
            row = candidate['profiles'][mode]
            if row['selection'] is not None and row['selection']['voice_id'] == voice_id:
                row['selection'] = None
                candidate['legacy_migrated'][mode] = True
                changed = True
        if changed:
            self._commit(candidate)
        return changed

    def _commit(self, candidate):
        candidate = _validate_document(candidate)
        raw = (json.dumps(candidate, ensure_ascii=False, allow_nan=False,
                          separators=(',', ':')) + '\n').encode('utf-8')
        if len(raw) > MAX_SETTINGS_BYTES:
            raise ValueError('voice_preferences_too_large')
        temporary = None
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode='wb', dir=self.path.parent,
                        prefix='.conversation-voices-', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            except OSError:
                self.save_error = True
                raise ValueError('voice_preferences_save_failed') from None
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
        self._document = candidate
        self.load_error = self.save_error = self.scope_mismatch = False
