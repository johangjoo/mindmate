"""Private per-account avatars with bounded, non-retrying generation jobs."""
import asyncio
import base64
import binascii
from collections import deque
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import threading
from urllib.parse import quote
from uuid import UUID, uuid4
import warnings

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

from server.avatar_prompts import FRAME_NAMES, MODEL, PROMPTS

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 25_000_000
MAX_GENERATED_BYTES = 20 * 1024 * 1024
MAX_ASSET_BYTES = 5 * 1024 * 1024
MAX_RESPONSE_BYTES = 30 * 1024 * 1024
LIMITS = {'max_bytes': MAX_UPLOAD_BYTES, 'max_avatars': 5}
AVATAR_ID = re.compile(r'^[0-9a-f]{32}$')
OWNER_ID = re.compile(r'^[0-9a-f]{64}$')


class AvatarError(Exception):
    def __init__(self, status_code, code):
        self.status_code, self.code = status_code, code
        super().__init__(code)


def now():
    return datetime.now(timezone.utc).isoformat()


def owner_key(user_id):
    if not isinstance(user_id, str) or not user_id or len(user_id) > 512:
        raise AvatarError(422, 'invalid_user')
    return hashlib.sha256(user_id.encode('utf-8')).hexdigest()


def _decode(data, *, generated=False):
    limit = MAX_GENERATED_BYTES if generated else MAX_UPLOAD_BYTES
    if not isinstance(data, bytes) or not data:
        raise AvatarError(422, 'invalid_generated_image' if generated else 'invalid_image')
    if len(data) > limit:
        raise AvatarError(413, 'image_too_large' if generated else 'upload_too_large')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in (('PNG',) if generated else ('PNG', 'JPEG', 'WEBP')):
                    raise AvatarError(422, 'invalid_image_format')
                if image.width * image.height > MAX_PIXELS or min(image.size) < 1:
                    raise AvatarError(413, 'image_too_large')
                if getattr(image, 'n_frames', 1) != 1:
                    raise AvatarError(422, 'animated_image_not_supported')
                image.load()
                return ImageOps.exif_transpose(image).convert('RGBA')
    except AvatarError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise AvatarError(422, 'invalid_generated_image' if generated else 'invalid_image') from None


def _png(image):
    # Rebuilding the image drops EXIF, ICC and textual metadata.
    clean = Image.frombytes('RGBA', image.size, image.tobytes())
    output = io.BytesIO()
    clean.save(output, format='PNG')
    return output.getvalue()


def normalize_upload(data):
    image = _decode(data)
    image.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
    return _png(image)


def normalize_frame(data):
    image = _decode(data, generated=True)
    alpha = image.getchannel('A')
    histogram = alpha.histogram()
    total = image.width * image.height
    transparent = sum(histogram[:9])
    visible = sum(histogram[32:])
    if visible < max(16, total * .005):
        raise AvatarError(422, 'empty_character')
    border = alpha.crop((0, 0, image.width, 1)).tobytes()
    border += alpha.crop((0, image.height - 1, image.width, image.height)).tobytes()
    border += alpha.crop((0, 0, 1, image.height)).tobytes()
    border += alpha.crop((image.width - 1, 0, image.width, image.height)).tobytes()
    if transparent < total * .05 or sum(v <= 8 for v in border) < len(border) * .90:
        raise AvatarError(422, 'transparent_background_required')
    # Fit the entire fixed canvas, never each frame's character bounding box.
    image.thumbnail((768, 768), Image.Resampling.LANCZOS)
    if max(image.size) < 768:
        scale = min(768 / image.width, 768 / image.height)
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    canvas = Image.new('RGBA', (768, 768))
    canvas.alpha_composite(image, ((768 - image.width) // 2, (768 - image.height) // 2))
    result = _png(canvas)
    if len(result) > MAX_ASSET_BYTES:
        raise AvatarError(413, 'generated_image_too_large')
    return result


class OpenAIImageProvider:
    """One HTTP request per frame; no transport or application retries."""
    def __init__(self, *, transport=None):
        self.transport = transport

    async def generate(self, image_png, prompt, *, safety_identifier):
        key = os.getenv('OPENAI_API_KEY', '').strip()
        if not key:
            raise AvatarError(503, 'image_service_not_configured')
        data = dict(model=MODEL, prompt=prompt, quality='high', complexity='medium', size='1024x1024',
                    background='transparent', output_format='png', n='1',
                    safety_identifier=safety_identifier)
        try:
            async with httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(180, connect=10)) as client:
                async with asyncio.timeout(240):
                    async with client.stream('POST', 'https://api.openai.com/v1/images/edits',
                            headers={'Authorization': 'Bearer ' + key}, data=data,
                            files={'image': ('reference.png', image_png, 'image/png')}) as response:
                        if response.status_code != 200:
                            code = {400: 'image_request_rejected', 401: 'image_service_auth_failed',
                                    403: 'image_service_access_denied', 429: 'image_service_rate_limited'}.get(
                                        response.status_code, 'image_service_rejected')
                            raise AvatarError(503, code)
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise AvatarError(502, 'image_response_too_large')
                            body.extend(chunk)
            value = json.loads(body)
            frames = value.get('data') if isinstance(value, dict) else None
            if not isinstance(frames, list) or len(frames) != 1 or not isinstance(frames[0], dict):
                raise ValueError()
            encoded = frames[0].get('b64_json')
            if not isinstance(encoded, str) or len(encoded) > MAX_RESPONSE_BYTES:
                raise ValueError()
            decoded = base64.b64decode(encoded, validate=True)
            if len(decoded) > MAX_GENERATED_BYTES:
                raise ValueError()
            return decoded
        except AvatarError:
            raise
        except (httpx.TimeoutException, TimeoutError):
            raise AvatarError(503, 'generation_timeout') from None
        except (httpx.HTTPError, ValueError, UnicodeError, binascii.Error):
            raise AvatarError(502, 'invalid_image_response') from None


class AvatarService:
    def __init__(self, root=None, provider=None, *, max_pending=4):
        default = Path(__file__).resolve().parents[1] / 'outputs/user-avatars'
        self.root = Path(root or os.getenv('MINDMATE_AVATAR_ROOT', str(default))).resolve()
        self.provider = provider or OpenAIImageProvider()
        if type(max_pending) is not int or not 1 <= max_pending <= 16:
            raise ValueError('invalid max_pending')
        self.max_pending = max_pending
        self._lock = threading.RLock()
        self._queue = deque()
        self._pending = set()
        self._worker = None
        self._wake = None
        self._start_lock = None
        self._started = False
        self._closing = False

    def _path(self, *parts):
        path = self.root.joinpath(*parts)
        try:
            path.resolve().relative_to(self.root)
            cursor = path
            while cursor != self.root:
                if cursor.is_symlink() or (hasattr(cursor, 'is_junction') and cursor.is_junction()):
                    raise ValueError()
                cursor = cursor.parent
        except (OSError, ValueError):
            raise AvatarError(404, 'avatar_not_found') from None
        return path

    def _read(self, owner):
        path = self._path(owner, 'index.json')
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError()
            data = json.loads(path.read_text('utf-8'))
            if (not isinstance(data, dict) or data.get('schema') != 1
                    or not isinstance(data.get('avatars'), dict) or not isinstance(data.get('requests'), dict)
                    or type(data.get('selection_version')) is not int):
                raise ValueError()
            return data
        except FileNotFoundError:
            return dict(schema=1, avatars={}, requests={}, selection=None, selection_version=0)
        except (OSError, ValueError, UnicodeError):
            raise AvatarError(503, 'avatar_storage_error') from None

    @staticmethod
    def _write_bytes(path, content):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                os.chmod(temporary, 0o600)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _write(self, owner, data):
        self._write_bytes(self._path(owner, 'index.json'), json.dumps(data, ensure_ascii=False, allow_nan=False).encode('utf-8'))

    @staticmethod
    def _find(data, avatar_id):
        if not isinstance(avatar_id, str) or not AVATAR_ID.fullmatch(avatar_id):
            raise AvatarError(404, 'avatar_not_found')
        avatar = data['avatars'].get(avatar_id)
        if not isinstance(avatar, dict):
            raise AvatarError(404, 'avatar_not_found')
        return avatar

    @staticmethod
    def _public(user_id, avatar):
        result = {key: avatar[key] for key in ('avatar_id', 'name', 'status', 'progress', 'revision',
                                              'created_at', 'updated_at', 'error')}
        result['frames'] = {}
        if avatar['status'] == 'ready':
            for name in FRAME_NAMES:
                result['frames'][name] = dict(avatar['frames'][name],
                    url=f"/users/{quote(user_id, safe='')}/avatars/{avatar['avatar_id']}/assets/{name}.png")
        return result

    def list(self, user_id):
        with self._lock:
            data = self._read(owner_key(user_id))
            return dict(avatars=[self._public(user_id, v) for v in data['avatars'].values()],
                        selection=data['selection'], selection_version=data['selection_version'], limits=dict(LIMITS))

    def get(self, user_id, avatar_id):
        with self._lock:
            return self._public(user_id, self._find(self._read(owner_key(user_id)), avatar_id))

    def current(self, user_id):
        with self._lock:
            data = self._read(owner_key(user_id))
            selection = data['selection']
            avatar = self._find(data, selection['avatar_id']) if selection else None
            if avatar and (avatar['status'] != 'ready' or avatar['revision'] != selection['revision']):
                raise AvatarError(503, 'avatar_storage_error')
            return dict(selection_version=data['selection_version'], avatar=self._public(user_id, avatar) if avatar else None)

    def select(self, user_id, payload):
        if (not isinstance(payload, dict) or set(payload) != {'avatar_id', 'selection_version'}
                or type(payload['selection_version']) is not int or payload['selection_version'] < 0):
            raise AvatarError(422, 'invalid_selection')
        with self._lock:
            owner = owner_key(user_id)
            data = self._read(owner)
            if payload['selection_version'] != data['selection_version']:
                raise AvatarError(409, 'selection_conflict')
            avatar = self._find(data, payload['avatar_id']) if payload['avatar_id'] is not None else None
            if avatar and avatar['status'] != 'ready':
                raise AvatarError(409, 'avatar_not_ready')
            data['selection'] = dict(avatar_id=avatar['avatar_id'], revision=avatar['revision']) if avatar else None
            data['selection_version'] += 1
            self._write(owner, data)
            return dict(selection=data['selection'], selection_version=data['selection_version'])

    def delete(self, user_id, avatar_id):
        with self._lock:
            owner = owner_key(user_id)
            data = self._read(owner)
            avatar = self._find(data, avatar_id)
            if avatar['status'] in ('queued', 'generating'):
                raise AvatarError(409, 'avatar_busy')
            del data['avatars'][avatar_id]
            if data['selection'] and data['selection']['avatar_id'] == avatar_id:
                data['selection'] = None
                data['selection_version'] += 1
            # Keep the idempotency tombstone so retries after deletion cannot rebill.
            self._write(owner, data)
            directory = self._path(owner, avatar_id)
            if directory.exists():
                shutil.rmtree(directory)
            return dict(deleted=True, selection=data['selection'], selection_version=data['selection_version'])

    def asset(self, user_id, avatar_id, frame):
        if frame not in FRAME_NAMES:
            raise AvatarError(404, 'asset_not_found')
        with self._lock:
            owner = owner_key(user_id)
            avatar = self._find(self._read(owner), avatar_id)
            if avatar['status'] != 'ready':
                raise AvatarError(404, 'asset_not_found')
            path = self._path(owner, avatar_id, frame + '.png')
            try:
                if path.stat().st_size > MAX_ASSET_BYTES:
                    raise ValueError()
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != avatar['frames'][frame]['sha256']:
                    raise ValueError()
                return content
            except (OSError, ValueError):
                raise AvatarError(503, 'avatar_storage_error') from None

    def _recover(self):
        if not self.root.exists():
            return
        with self._lock:
            for directory in self.root.iterdir():
                if not OWNER_ID.fullmatch(directory.name) or not directory.is_dir():
                    continue
                owner = directory.name
                data = self._read(owner)
                changed = False
                for avatar in data['avatars'].values():
                    if avatar['status'] in ('queued', 'generating'):
                        avatar.update(status='error', error='generation_interrupted', updated_at=now(), frames={})
                        target = self._path(owner, avatar['avatar_id'])
                        if target.exists():
                            shutil.rmtree(target)
                        changed = True
                if changed:
                    self._write(owner, data)

    async def start(self):
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self._started:
                return
            if self._closing:
                raise AvatarError(503, 'avatar_service_stopping')
            await asyncio.to_thread(self._recover)
            self._wake = asyncio.Event()
            self._worker = asyncio.create_task(self._work(), name='avatar-generation')
            self._started = True

    async def submit(self, user_id, name, image, idempotency_key):
        await self.start()
        owner = owner_key(user_id)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 for c in name):
            raise AvatarError(422, 'invalid_name')
        name = name.strip()
        try:
            request_id = str(UUID(idempotency_key))
        except (ValueError, TypeError, AttributeError):
            raise AvatarError(422, 'invalid_idempotency_key') from None
        if not isinstance(image, bytes) or not image:
            raise AvatarError(422, 'invalid_image')
        if len(image) > MAX_UPLOAD_BYTES:
            raise AvatarError(413, 'upload_too_large')
        fingerprint = hashlib.sha256(name.encode() + b'\0' + image).hexdigest()
        def existing(data):
            previous = data['requests'].get(request_id)
            if previous:
                if previous['fingerprint'] != fingerprint:
                    raise AvatarError(409, 'idempotency_conflict')
                if previous['avatar_id'] not in data['avatars']:
                    raise AvatarError(409, 'avatar_deleted')
                return self._public(user_id, self._find(data, previous['avatar_id']))
            return None
        with self._lock:
            previous = existing(self._read(owner))
            if previous:
                return {'avatar': previous}
        normalized = await asyncio.to_thread(normalize_upload, image)
        with self._lock:
            data = self._read(owner)
            previous = existing(data)
            if previous:
                return {'avatar': previous}
            if self._closing:
                raise AvatarError(503, 'avatar_service_stopping')
            if owner in self._pending:
                raise AvatarError(409, 'avatar_busy')
            if len(self._pending) >= self.max_pending:
                raise AvatarError(429, 'avatar_queue_full')
            if len(data['avatars']) >= LIMITS['max_avatars']:
                raise AvatarError(409, 'avatar_limit_reached')
            if len(data['requests']) >= 10000:
                raise AvatarError(429, 'avatar_request_limit')
            stamp = now()
            avatar = dict(avatar_id=uuid4().hex, name=name, status='queued', progress=0,
                          revision=1, created_at=stamp, updated_at=stamp, error=None, frames={})
            data['avatars'][avatar['avatar_id']] = avatar
            data['requests'][request_id] = dict(avatar_id=avatar['avatar_id'], fingerprint=fingerprint)
            self._write(owner, data)
            self._pending.add(owner)
            self._queue.append((owner, avatar['avatar_id'], normalized))
            self._wake.set()
            return {'avatar': self._public(user_id, avatar)}

    def _update(self, owner, avatar_id, **changes):
        with self._lock:
            data = self._read(owner)
            avatar = self._find(data, avatar_id)
            avatar.update(changes, updated_at=now())
            self._write(owner, data)

    def _failed(self, owner, avatar_id, code):
        with self._lock:
            target = self._path(owner, avatar_id)
            if target.exists():
                shutil.rmtree(target)
            self._update(owner, avatar_id, status='error', error=code, frames={})

    async def _generate(self, owner, avatar_id, source):
        try:
            self._update(owner, avatar_id, status='generating')
            frames = {}
            idle = None
            for index, frame in enumerate(FRAME_NAMES):
                async with asyncio.timeout(240):
                    generated = await self.provider.generate(source if index == 0 else idle, PROMPTS[index],
                                                             safety_identifier=owner)
                normalized = await asyncio.to_thread(normalize_frame, generated)
                if index == 0:
                    idle = normalized
                    source = None
                self._write_bytes(self._path(owner, avatar_id, frame + '.png'), normalized)
                frames[frame] = dict(sha256=hashlib.sha256(normalized).hexdigest(), bytes=len(normalized), width=768, height=768)
                self._update(owner, avatar_id, progress=index + 1)
            self._update(owner, avatar_id, status='ready', error=None, frames=frames)
        except asyncio.CancelledError:
            try:
                self._failed(owner, avatar_id, 'generation_interrupted')
            except (AvatarError, OSError):
                # Preserve cancellation even if the disk is unavailable. Recovery
                # will mark the persisted in-progress record on the next startup.
                pass
            raise
        except AvatarError as error:
            self._failed(owner, avatar_id, error.code)
        except TimeoutError:
            self._failed(owner, avatar_id, 'generation_timeout')
        except Exception:
            self._failed(owner, avatar_id, 'generation_failed')
        finally:
            source = None

    async def _work(self):
        while True:
            await self._wake.wait()
            with self._lock:
                if not self._queue:
                    self._wake.clear()
                    continue
                owner, avatar_id, source = self._queue.popleft()
            try:
                await self._generate(owner, avatar_id, source)
            except asyncio.CancelledError:
                raise
            except Exception:
                # A storage failure must not kill the queue or cause an automatic retry.
                pass
            finally:
                source = None
                with self._lock:
                    self._pending.discard(owner)

    async def shutdown(self):
        self._closing = True
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
        with self._lock:
            while self._queue:
                owner, avatar_id, _ = self._queue.popleft()
                try:
                    self._failed(owner, avatar_id, 'generation_interrupted')
                except (AvatarError, OSError):
                    pass
            self._pending.clear()
