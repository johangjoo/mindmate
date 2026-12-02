"""Per-account, immutable reference audio and transcript revisions."""
import asyncio
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import threading
from uuid import uuid4

from server.voice_transcription import LocalTranscriber, TranscriptionError, MAX_UPLOAD_BYTES, LANGUAGE_CODE, sniff_format

SUPPORTED_MODELS = ('qwen-0.6b', 'qwen-1.7b')
# OpenAI Realtime audio.output.voice presets. Custom references use the Qwen path.
REALTIME_VOICES = ('alloy', 'ash', 'ballad', 'coral', 'echo', 'sage', 'shimmer', 'verse', 'marin', 'cedar')
LIMITS = {'max_upload_bytes': MAX_UPLOAD_BYTES, 'min_seconds': 3, 'max_seconds': 30,
          'max_voices': 5, 'max_pending_per_user': 1}
VOICE_ID = re.compile(r'^[0-9a-f]{32}$')
OWNER_ID = re.compile(r'^[0-9a-f]{64}$')


class VoiceProfileError(Exception):
    def __init__(self, status_code, code):
        self.status_code, self.code = status_code, code
        super().__init__(code)


def now():
    return datetime.now(timezone.utc).isoformat()


def owner_key(user_id):
    if not isinstance(user_id, str) or not user_id or len(user_id) > 512:
        raise VoiceProfileError(422, 'invalid_user')
    return hashlib.sha256(user_id.encode('utf-8')).hexdigest()


class VoiceService:
    def __init__(self, root=None, transcriber=None):
        base = Path(__file__).resolve().parents[1] / 'outputs/user-voices'
        self.root = Path(root or os.getenv('MINDMATE_VOICE_ROOT', str(base))).resolve()
        self.transcriber = transcriber or LocalTranscriber()
        self._lock = threading.RLock()
        self._queue = deque()
        self._worker = None
        self._wake = None
        self._start_lock = None
        self._started = False
        self._closing = False
        self._active = None

    def _path(self, *parts):
        path = self.root.joinpath(*parts)
        try:
            path.resolve().relative_to(self.root)
            cursor = path
            while cursor != self.root:
                if cursor.is_symlink() or (hasattr(cursor, 'is_junction') and cursor.is_junction()):
                    raise ValueError('symlink')
                cursor = cursor.parent
        except (ValueError, OSError):
            raise VoiceProfileError(404, 'voice_not_found') from None
        return path

    def _voice_dir(self, user_id, voice_id):
        if not isinstance(voice_id, str) or not VOICE_ID.fullmatch(voice_id):
            raise VoiceProfileError(404, 'voice_not_found')
        return self._path(owner_key(user_id), voice_id)

    @staticmethod
    def _read(path, *, missing='voice_not_found'):
        try:
            if path.stat().st_size > 32768:
                raise ValueError()
            value = json.loads(path.read_text('utf-8'))
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except FileNotFoundError:
            raise VoiceProfileError(404, missing) from None
        except (OSError, ValueError, UnicodeError):
            raise VoiceProfileError(503, 'voice_storage_error') from None

    @staticmethod
    def _write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _meta(self, user_id, voice_id):
        directory = self._voice_dir(user_id, voice_id)
        meta = self._read(self._path(owner_key(user_id), voice_id, 'meta.json'))
        if meta.get('schema') != 1 or meta.get('voice_id') != voice_id:
            raise VoiceProfileError(503, 'voice_storage_error')
        return directory, meta

    @staticmethod
    def _public(meta):
        return {key: meta.get(key) for key in ('voice_id', 'name', 'status', 'transcript', 'revision',
                                               'duration_s', 'detected_language', 'created_at', 'updated_at', 'error')}

    def get(self, user_id, voice_id):
        with self._lock:
            return self._public(self._meta(user_id, voice_id)[1])

    def list(self, user_id):
        with self._lock:
            directory = self._path(owner_key(user_id))
            voices = []
            if directory.exists():
                for child in directory.iterdir():
                    if VOICE_ID.fullmatch(child.name) and child.is_dir():
                        voices.append(self.get(user_id, child.name))
            voices.sort(key=lambda item: item['created_at'], reverse=True)
            settings = self.preferences(user_id)
            return {'voices': voices, 'selection': self._custom(settings['preference']), **settings,
                    'limits': dict(LIMITS), 'supported_models': list(SUPPORTED_MODELS)}

    @staticmethod
    def _custom(preference):
        if preference and preference['mode'] == 'custom':
            return {k: preference[k] for k in ('voice_id', 'revision', 'tts_model')}
        return None

    def _current(self, user_id):
        path = self._path(owner_key(user_id), 'selection.json')
        if not path.exists():
            return None, 0, False
        document = self._read(path)
        version = document.get('version', 0)
        realtime = document.get('realtime_voice')
        protected = document.get('require_reselection', False)
        if (document.get('schema') != 1 or 'selection' not in document or
                type(version) is not int or version < 0 or type(protected) is not bool):
            raise VoiceProfileError(503, 'voice_storage_error')
        selection = document['selection']
        if selection is not None:
            if (not isinstance(selection, dict) or set(selection) != {'voice_id', 'revision', 'tts_model'} or
                    selection['tts_model'] not in SUPPORTED_MODELS or realtime is not None):
                raise VoiceProfileError(503, 'voice_storage_error')
            self.resolve_reference(user_id, selection['voice_id'], selection['revision'])
            return {'mode': 'custom', **selection}, version, protected
        if realtime is None:
            return None, version, False
        if realtime not in REALTIME_VOICES:
            raise VoiceProfileError(503, 'voice_storage_error')
        return {'mode': 'realtime', 'voice': realtime}, version, False

    def preferences(self, user_id):
        with self._lock:
            preference, version, _ = self._current(user_id)
            return dict(preference=preference, version=version, realtime_voices=list(REALTIME_VOICES))

    def get_selection(self, user_id):
        with self._lock:
            preference, _, _ = self._current(user_id)
            return self._custom(preference)

    def resolve_reference(self, user_id, voice_id, revision, *, current_only=False):
        with self._lock:
            directory, meta = self._meta(user_id, voice_id)
            if type(revision) is not int or revision < 1:
                raise VoiceProfileError(422, 'invalid_revision')
            if meta.get('status') != 'ready' or type(meta.get('revision')) is not int or revision > meta['revision']:
                raise VoiceProfileError(409, 'voice_not_ready')
            if current_only and revision != meta['revision']:
                raise VoiceProfileError(409, 'revision_conflict')
            item = self._read(self._path(owner_key(user_id), voice_id, 'revisions', str(revision) + '.json'))
            if (item.get('schema') != 1 or item.get('status') != 'ready' or item.get('revision') != revision
                    or not isinstance(item.get('transcript'), str) or not item['transcript'].strip()
                    or item.get('audio_sha256') != meta.get('audio_sha256')):
                raise VoiceProfileError(503, 'voice_storage_error')
            audio = self._path(owner_key(user_id), voice_id, 'reference.wav')
            if not audio.is_file():
                raise VoiceProfileError(503, 'voice_storage_error')
            return {'owner_key': owner_key(user_id), 'voice_id': voice_id, 'revision': revision}

    def confirm(self, user_id, voice_id, transcript, require_unselected=False):
        if not isinstance(transcript, str) or not 1 <= len(transcript.strip()) <= 2000 or '\x00' in transcript:
            raise VoiceProfileError(422, 'invalid_transcript')
        with self._lock:
            directory, meta = self._meta(user_id, voice_id)
            if require_unselected:
                selection = self.get_selection(user_id)
                if selection and selection['voice_id'] == voice_id:
                    raise VoiceProfileError(409, 'voice_in_use')
            if meta['status'] not in ('review', 'ready'):
                raise VoiceProfileError(409, 'voice_not_ready')
            revision = meta['revision'] + 1
            target = self._path(owner_key(user_id), voice_id, 'revisions', str(revision) + '.json')
            target.parent.mkdir(parents=True, exist_ok=True)
            item = dict(schema=1, status='ready', revision=revision, transcript=transcript.strip(),
                        audio_sha256=meta['audio_sha256'], detected_language=meta.get('detected_language'))
            try:
                with target.open('x', encoding='utf-8') as stream:
                    json.dump(item, stream, ensure_ascii=False)
            except FileExistsError:
                raise VoiceProfileError(409, 'revision_conflict') from None
            meta.update(status='ready', transcript=item['transcript'], revision=revision, updated_at=now(), error=None)
            self._write(directory / 'meta.json', meta)
            return self._public(meta)

    def _validate_custom(self, user_id, selection):
        if not isinstance(selection, dict) or set(selection) != {'voice_id', 'revision', 'tts_model'}:
            raise VoiceProfileError(422, 'invalid_selection')
        if selection['tts_model'] not in SUPPORTED_MODELS:
            raise VoiceProfileError(422, 'unsupported_voice_model')
        self.resolve_reference(user_id, selection['voice_id'], selection['revision'])
        if self._meta(user_id, selection['voice_id'])[1]['revision'] != selection['revision']:
            raise VoiceProfileError(409, 'revision_conflict')

    def _store_preference(self, user_id, preference, version, *, protect=False):
        self._write(self._path(owner_key(user_id), 'selection.json'), {
            'schema': 1, 'version': version, 'selection': self._custom(preference),
            'realtime_voice': preference.get('voice') if preference else None,
            'require_reselection': protect,
        })

    def save_preferences(self, user_id, body):
        if (set(body) != {'preference', 'expected_version'} or type(body['expected_version']) is not int or
                body['expected_version'] < 0):
            raise VoiceProfileError(422, 'invalid_preference')
        preference = body['preference']
        if preference is not None and not isinstance(preference, dict):
            raise VoiceProfileError(422, 'invalid_preference')
        custom = preference is not None and preference.get('mode') == 'custom'
        if custom:
            if (set(preference) != {'mode', 'voice_id', 'revision', 'tts_model'} or
                    type(preference['revision']) is not int or preference['revision'] < 1):
                raise VoiceProfileError(422, 'invalid_preference')
        elif preference is not None and (preference.get('mode') != 'realtime' or set(preference) != {'mode', 'voice'} or
                preference['voice'] not in REALTIME_VOICES):
            raise VoiceProfileError(422, 'invalid_preference')
        with self._lock:
            current, version, protected = self._current(user_id)
            same = current == preference and protected == custom
            # The server may have completed the previous save before its response was lost.
            if same and body['expected_version'] in (version, version - 1):
                return self.preferences(user_id)
            if version != body['expected_version']:
                raise VoiceProfileError(409, 'voice_settings_conflict')
            if custom:
                self._validate_custom(user_id, self._custom(preference))
            self._store_preference(user_id, preference, version + 1, protect=custom)
            return self.preferences(user_id)

    def select(self, user_id, selection):
        """Legacy clients select/clear their Qwen reference with this operation."""
        with self._lock:
            current, version, _ = self._current(user_id)
            if selection is not None:
                self._validate_custom(user_id, selection)
            if self._custom(current) != selection:
                preference = {'mode': 'custom', **selection} if selection else None
                self._store_preference(user_id, preference, version + 1)
            return dict(selection) if selection else None

    def delete(self, user_id, voice_id, require_unselected=False):
        with self._lock:
            directory, meta = self._meta(user_id, voice_id)
            if meta['status'] == 'processing':
                raise VoiceProfileError(409, 'voice_processing')
            preference, version, protected = self._current(user_id)
            if preference and preference.get('voice_id') == voice_id:
                if protected or require_unselected:
                    raise VoiceProfileError(409, 'voice_in_use')
                self._store_preference(user_id, None, version + 1)
            # Only a validated server-generated per-voice directory can be removed.
            directory.resolve().relative_to(self.root)
            shutil.rmtree(directory)

    def _recover(self):
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            for owner in self.root.iterdir():
                if not OWNER_ID.fullmatch(owner.name) or not owner.is_dir() or owner.is_symlink():
                    continue
                for folder in owner.iterdir():
                    if not VOICE_ID.fullmatch(folder.name) or not folder.is_dir() or folder.is_symlink():
                        continue
                    path = self._path(owner.name, folder.name, 'meta.json')
                    try:
                        meta = self._read(path)
                        if meta.get('status') == 'processing':
                            meta.update(status='error', error='processing_interrupted', updated_at=now())
                            self._write(path, meta)
                            for name in ('upload.bin', 'asr.wav', 'transcript.txt', 'transcript.json'):
                                self._path(owner.name, folder.name, name).unlink(missing_ok=True)
                    except (VoiceProfileError, OSError):
                        continue

    async def start(self):
        if self._started:
            return
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self._started:
                return
            await asyncio.to_thread(self._recover)
            self._closing = False
            self._wake = asyncio.Event()
            self._started = True
            self._worker = asyncio.create_task(self._work_loop())

    async def submit(self, user_id, name, audio):
        await self.start()
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise VoiceProfileError(422, 'invalid_voice_name')
        if not isinstance(audio, bytes) or not audio:
            raise VoiceProfileError(422, 'empty_audio')
        if len(audio) > MAX_UPLOAD_BYTES:
            raise VoiceProfileError(413, 'upload_too_large')
        try:
            sniff_format(audio[:32])
        except TranscriptionError as error:
            raise VoiceProfileError(422, error.code) from None
        def reserve():
            with self._lock:
                if self._closing or len(self._queue) >= 4:
                    raise VoiceProfileError(503, 'voice_queue_full')
                existing = self.list(user_id)['voices']
                if any(voice['status'] == 'processing' for voice in existing):
                    raise VoiceProfileError(409, 'voice_processing')
                if len(existing) >= LIMITS['max_voices']:
                    raise VoiceProfileError(409, 'voice_limit')
                voice_id = uuid4().hex
                directory = self._voice_dir(user_id, voice_id)
                directory.mkdir(parents=True, exist_ok=False)
                stamp = now()
                meta = dict(schema=1, voice_id=voice_id, name=name.strip(), status='processing',
                            transcript='', revision=0, duration_s=None, audio_sha256=None,
                            detected_language=None, created_at=stamp, updated_at=stamp, error=None)
                try:
                    (directory / 'upload.bin').write_bytes(audio)
                    self._write(directory / 'meta.json', meta)
                except OSError:
                    shutil.rmtree(directory)
                    raise VoiceProfileError(503, 'voice_storage_error') from None
                self._queue.append((user_id, voice_id))
                return self._public(meta)
        result = await asyncio.to_thread(reserve)
        self._wake.set()
        return result

    def _process(self, user_id, voice_id):
        directory = self._voice_dir(user_id, voice_id)
        try:
            values = self.transcriber(directory)
            language = values.get('detected_language')
            if language is not None and (not isinstance(language, str) or not LANGUAGE_CODE.fullmatch(language)):
                raise TranscriptionError('language_detection_failed')
            with self._lock:
                _, meta = self._meta(user_id, voice_id)
                meta.update(status='review', transcript=values['transcript'], duration_s=values['duration_s'],
                            audio_sha256=values['audio_sha256'], detected_language=language, updated_at=now(), error=None)
                self._write(directory / 'meta.json', meta)
        except Exception as error:
            code = error.code if isinstance(error, TranscriptionError) else 'audio_processing_failed'
            self._fail_job(user_id, voice_id, code)
        finally:
            for name in ('upload.bin', 'asr.wav', 'transcript.txt', 'transcript.json'):
                try:
                    self._path(owner_key(user_id), voice_id, name).unlink(missing_ok=True)
                except (OSError, VoiceProfileError):
                    self._fail_job(user_id, voice_id, 'voice_storage_error')

    def _fail_job(self, user_id, voice_id, code):
        # Storage/cleanup failures must not terminate the single queue consumer.
        with self._lock:
            try:
                directory, meta = self._meta(user_id, voice_id)
                meta.update(status='error', error=code, updated_at=now())
                self._write(directory / 'meta.json', meta)
            except (VoiceProfileError, OSError):
                pass

    async def _work_loop(self):
        while True:
            await self._wake.wait()
            while True:
                with self._lock:
                    if self._closing or not self._queue:
                        self._wake.clear()
                        break
                    item = self._queue.popleft()
                    self._active = item
                try:
                    await asyncio.to_thread(self._process, *item)
                except Exception:
                    await asyncio.to_thread(self._fail_job, *item, 'audio_processing_failed')
                finally:
                    with self._lock:
                        self._active = None
            if self._closing:
                return

    async def shutdown(self):
        if not self._started:
            return
        with self._lock:
            self._closing = True
            pending = list(self._queue)
            self._queue.clear()
        for user_id, voice_id in pending:
            def fail_pending(user=user_id, voice=voice_id):
                self._fail_job(user, voice, 'processing_interrupted')
                try:
                    self._path(owner_key(user), voice, 'upload.bin').unlink(missing_ok=True)
                except (OSError, VoiceProfileError):
                    pass
            await asyncio.to_thread(fail_pending)
        self._wake.set()
        # The active bounded subprocess finishes before shutdown returns; no orphan worker.
        await asyncio.shield(self._worker)
        self._started = False
