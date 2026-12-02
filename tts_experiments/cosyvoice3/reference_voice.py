"""Read immutable, server-owned voice references from the shared PC/WSL store."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import wave


MAX_METADATA_BYTES = 16384
MAX_AUDIO_BYTES = 24000 * 2 * 30 + 4096


class ReferenceVoiceError(ValueError):
    def __init__(self, code="invalid_voice_reference", status=422):
        self.code, self.status = code, status
        super().__init__(code)


def validate_reference(value):
    if not isinstance(value, dict) or set(value) != {"owner_key", "voice_id", "revision"}:
        raise ReferenceVoiceError()
    for field, size in (("owner_key", 64), ("voice_id", 32)):
        if not isinstance(value[field], str) or not re.fullmatch(r"[0-9a-f]{%d}" % size, value[field]):
            raise ReferenceVoiceError()
    if type(value["revision"]) is not int or not 1 <= value["revision"] <= 2147483647:
        raise ReferenceVoiceError()
    return dict(value)


def default_root():
    # This source is shared by Windows and WSL; do not accept a path from HTTP.
    configured = os.getenv("MINDMATE_VOICE_ROOT", "").strip()
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "outputs/user-voices"


def _read(root, parts, limit):
    path = root
    try:
        for part in parts:
            path = path / part
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise ReferenceVoiceError("invalid_voice_storage")
        path.resolve().relative_to(root)
        with path.open("rb") as stream:
            value = stream.read(limit + 1)
        if len(value) > limit:
            raise ReferenceVoiceError("invalid_voice_storage")
        return path, value
    except FileNotFoundError:
        raise ReferenceVoiceError("voice_reference_not_found", 404) from None
    except ReferenceVoiceError:
        raise
    except (OSError, ValueError):
        raise ReferenceVoiceError("invalid_voice_storage") from None


def _json(root, parts):
    _, raw = _read(root, parts, MAX_METADATA_BYTES)
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or type(value.get("schema")) is not int or value["schema"] != 1:
            raise ValueError()
        return value
    except (ValueError, UnicodeError):
        raise ReferenceVoiceError("invalid_voice_metadata") from None


@dataclass(frozen=True)
class ReferenceVoice:
    owner_key: str
    voice_id: str
    revision: int
    prompt_audio: Path
    prompt_text: str
    fingerprint: str

    def cache_key(self, model):
        return ("user", self.owner_key, self.voice_id, self.revision, model)


def load_reference(value, *, root=None):
    reference = validate_reference(value)
    root = Path(root if root is not None else default_root()).expanduser().resolve()
    owner, voice, revision = (reference[k] for k in ("owner_key", "voice_id", "revision"))
    prefix = [owner, voice]
    meta = _json(root, prefix + ["meta.json"])
    if meta.get("status") == "deleted":
        raise ReferenceVoiceError("voice_reference_not_found", 404)
    if meta.get("status") != "ready":
        raise ReferenceVoiceError("voice_not_ready")
    latest = meta.get("revision")
    if type(latest) is not int or latest < 1:
        raise ReferenceVoiceError("invalid_voice_metadata")
    if revision > latest:
        raise ReferenceVoiceError("voice_reference_not_found", 404)
    recorded = _json(root, prefix + ["revisions", f"{revision}.json"])
    if recorded.get("status") != "ready" or type(recorded.get("revision")) is not int or recorded["revision"] != revision:
        raise ReferenceVoiceError("invalid_voice_revision")
    transcript, digest = recorded.get("transcript"), recorded.get("audio_sha256")
    if not isinstance(transcript, str) or not transcript.strip() or len(transcript) > 2000:
        raise ReferenceVoiceError("invalid_voice_transcript")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ReferenceVoiceError("invalid_voice_audio")
    path, audio = _read(root, prefix + ["reference.wav"], MAX_AUDIO_BYTES)
    if hashlib.sha256(audio).hexdigest() != digest:
        raise ReferenceVoiceError("voice_audio_hash_mismatch")
    try:
        with wave.open(io.BytesIO(audio), "rb") as stream:
            count = stream.getnframes()
            if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getcomptype()) != (1, 2, 24000, "NONE"):
                raise ValueError()
            if not 3 * 24000 <= count <= 30 * 24000 or len(stream.readframes(count)) != count * 2:
                raise ValueError()
    except (ValueError, EOFError, wave.Error):
        raise ReferenceVoiceError("invalid_voice_audio") from None
    fingerprint = hashlib.sha256((digest + "\n" + transcript).encode("utf-8")).hexdigest()
    return ReferenceVoice(owner, voice, revision, path, transcript, fingerprint)
