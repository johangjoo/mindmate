"""Local Pi controls. No accounts, credentials, transcripts or images."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


DEFAULT_PATH = Path(__file__).resolve().parents[1] / 'settings/pi_kiosk.local.json'
FREQUENCIES = frozenset({'high', 'medium', 'low'})
DEFAULTS = {'memory_enabled': True, 'proactive_frequency': 'high'}


def validate(values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError('Invalid Pi settings')
    if type(values['memory_enabled']) is not bool or values['proactive_frequency'] not in FREQUENCIES:
        raise ValueError('Invalid Pi settings')
    return dict(values)


class PiSettings:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH

    def load(self):
        try:
            raw = self.path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return dict(DEFAULTS)
        if len(raw) > 4096:
            raise ValueError('Invalid Pi settings')
        return validate(json.loads(raw))

    def save(self, values):
        values = validate(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             prefix='.' + self.path.name + '.', delete=False) as output:
                temporary = Path(output.name)
                os.chmod(temporary, 0o600)
                json.dump(values, output, ensure_ascii=False)
                output.write('\n')
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
