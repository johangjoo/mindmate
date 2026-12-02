"""Local recovery IDs and original request fields for lost create acknowledgements."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from pc_test_app.prompt_voices import creation, record
from pc_test_app.voice_library import VoiceLibraryError


class PromptVoiceJournal:
    def __init__(self, path=None, *, scope):
        self.path = Path(path) if path else None
        self.scope, self.rows, self.load_error = scope, {}, False
        if self.path is not None:
            try:
                with self.path.open('rb') as stream:
                    raw = stream.read(65537)
                value = json.loads(raw)
                if (len(raw) > 65536 or type(value) is not dict
                        or set(value) != {'schema', 'scope_sha256', 'requests'}
                        or type(value['schema']) is not int or value['schema'] != 1
                        or value['scope_sha256'] != scope or type(value['requests']) is not list
                        or len(value['requests']) > 5):
                    raise ValueError()
                rows = [record(r) for r in value['requests']]
                if len({r['request_id'] for r in rows}) != len(rows):
                    raise ValueError()
                self.rows = {r['request_id']: r for r in rows}
            except FileNotFoundError:
                pass
            except (OSError, ValueError, UnicodeError):
                self.load_error = True

    def _save(self, rows):
        if self.load_error:
            raise VoiceLibraryError('prompt_voice_recovery_error', 409)
        if self.path is not None:
            temporary = None
            try:
                raw = json.dumps(dict(schema=1, scope_sha256=self.scope,
                                      requests=list(rows.values())), ensure_ascii=False).encode('utf-8')
                if len(raw) > 65536:
                    raise ValueError()
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode='wb', dir=self.path.parent,
                        prefix='.prompt-requests-', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(raw); stream.flush(); os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            except (OSError, ValueError, UnicodeError):
                raise VoiceLibraryError('prompt_voice_recovery_error', 503) from None
            finally:
                if temporary is not None:
                    try: temporary.unlink(missing_ok=True)
                    except OSError: pass
        self.rows = deepcopy(rows)

    def before_create(self, value):
        value = creation(value)
        old = self.rows.get(value['request_id'])
        if old:
            if any(old[key] != value[key] for key in ('name', 'prompt')):
                raise VoiceLibraryError('prompt_voice_conflict', 409)
            return deepcopy(old)
        if len(self.rows) >= 5:
            raise VoiceLibraryError('prompt_voice_recovery_required', 409)
        now = datetime.now(timezone.utc).isoformat()
        row = dict(**value, voice_id=None, status='outcome_unknown', created_at=now,
                   updated_at=now, error='create_ack_unknown')
        self._save({**self.rows, value['request_id']: row})
        return deepcopy(row)

    def acknowledge(self, records):
        for row in records:
            old = self.rows.get(row['request_id'])
            if old and any(old[k] != row[k] for k in ('name', 'prompt')):
                raise VoiceLibraryError('invalid_prompt_voice_response', 502)
        remaining = deepcopy(self.rows)
        for row in records:
            identifier = row['request_id']
            if identifier in remaining:
                if row['status'] in ('creating', 'outcome_unknown', 'deleting', 'delete_unknown'):
                    remaining[identifier] = deepcopy(row)
                else:
                    remaining.pop(identifier)
        if remaining != self.rows:
            self._save(remaining)

    def reject_fresh(self, identifier):
        """Caller proved this UUID's first POST was rejected before dispatch."""
        self._save({key: row for key, row in self.rows.items() if key != identifier})

    def unresolved(self):
        return deepcopy(list(self.rows.values()))
