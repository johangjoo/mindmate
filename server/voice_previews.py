"""Short-lived account-scoped WAVs for native mobile media requests."""
import asyncio
from dataclasses import dataclass
import secrets
import time


PREVIEW_TTL_SECONDS = 120
MAX_PREVIEW_CLIPS = 16


@dataclass
class PreviewClip:
    user_id: str
    session: str | None
    voice_id: str
    revision: int
    wav: bytes
    deadline: float
    timer: asyncio.TimerHandle


class PreviewClips:
    def __init__(self):
        self.clips: dict[str, PreviewClip] = {}

    def discard(self, handle):
        clip = self.clips.pop(handle, None)
        if clip:
            clip.timer.cancel()

    def issue(self, user_id, session, voice_id, revision, wav):
        if len(self.clips) >= MAX_PREVIEW_CLIPS:
            self.discard(next(iter(self.clips)))
        handle = secrets.token_hex(24)
        deadline = time.monotonic() + PREVIEW_TTL_SECONDS
        timer = asyncio.get_running_loop().call_later(PREVIEW_TTL_SECONDS, self.discard, handle)
        self.clips[handle] = PreviewClip(user_id, session, voice_id, revision, wav, deadline, timer)
        return {'handle': handle, 'expires_at': int((time.time() + PREVIEW_TTL_SECONDS) * 1000)}

    def find(self, handle, user_id, session):
        clip = self.clips.get(handle)
        if clip is None:
            return None
        if time.monotonic() >= clip.deadline:
            self.discard(handle)
            return None
        if clip.user_id != user_id or clip.session != session:
            return None
        return clip
