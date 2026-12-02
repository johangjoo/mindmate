"""Local model-only preferences; no credentials, transcripts or device settings."""
import json
import os
from pathlib import Path
import tempfile

from tts_client import validate_tts_model


class VoiceSettings:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self.model = 'cosyvoice'
        self.load_error = False
        self.save_error = False
        if self.path is not None:
            try:
                with self.path.open(encoding='utf-8') as stream:
                    raw = stream.read(4097)
                if len(raw) > 4096:
                    raise ValueError('Preference size limit')
                data = json.loads(raw)
                if (not isinstance(data, dict) or set(data) != {'schema', 'tts_model'}
                        or type(data['schema']) is not int or data['schema'] != 1):
                    raise ValueError('Preference schema')
                self.model = validate_tts_model(data['tts_model'])
            except FileNotFoundError:
                pass
            except (OSError, UnicodeError, ValueError):
                self.load_error = True

    def save(self, model):
        model = validate_tts_model(model)
        temporary = None
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                        dir=self.path.parent, prefix='.voice-', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    json.dump({'schema': 1, 'tts_model': model}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            except OSError as exc:
                self.save_error = True
                raise ValueError('음성 모델 설정을 저장하지 못했습니다. 선택은 변경되지 않았습니다.') from exc
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
        self.model = model
        self.load_error = False
        self.save_error = False
