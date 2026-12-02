"""Account-owned prompt-generated Live voices, separate from reference WAVs.

OpenAI documents create/delete, but no voice listing or create-idempotency API:
https://developers.openai.com/api/reference/resources/audio/subresources/voices
Keep request tombstones locally. An uncertain create is never retried upstream.
No method in this service changes the user's selected playback voice.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response


VOICE_URL = "https://api.openai.com/v1/audio/voices"
LIMITS = {"name_chars": 256, "prompt_chars": 2000, "organization_voices": 100,
          "max_voices": 5, "max_pending_per_user": 1}
PROVIDER_TIMEOUT = 90.0
SHUTDOWN_TIMEOUT = 10.0
_VOICE_ID = re.compile(r"voice_[A-Za-z0-9_-]{1,240}\Z")
_REQUEST_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_STATES = {"creating", "ready", "failed", "outcome_unknown", "deleting", "delete_failed", "delete_unknown", "deleted"}
_PUBLIC = ("request_id", "voice_id", "name", "prompt", "status", "created_at", "updated_at", "error")


class LiveVoiceError(Exception):
    def __init__(self, status_code, code):
        self.status_code, self.code = status_code, code
        super().__init__(code)


class _Busy(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _owner(user_id):
    if not isinstance(user_id, str) or not user_id or len(user_id) > 512:
        raise LiveVoiceError(422, "invalid_user")
    try:
        return hashlib.sha256(user_id.encode("utf-8")).hexdigest()
    except UnicodeError:
        raise LiveVoiceError(422, "invalid_user") from None


def _request_id(value):
    try:
        if not isinstance(value, str):
            raise ValueError()
        return str(UUID(value))
    except (ValueError, AttributeError):
        raise LiveVoiceError(422, "invalid_request_id") from None


def _body(body):
    if not isinstance(body, dict) or set(body) != {"request_id", "name", "prompt"}:
        raise LiveVoiceError(422, "invalid_voice_request")
    result = {"request_id": _request_id(body["request_id"])}
    for field, limit in (("name", 256), ("prompt", 2000)):
        value = body[field]
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise LiveVoiceError(422, "invalid_voice_" + field)
        try:
            value.encode("utf-8")
        except UnicodeError:
            raise LiveVoiceError(422, "invalid_voice_" + field) from None
        # Keep the acknowledged payload identical to the client's durable request.
        result[field] = value
    return result


def _fingerprint(body):
    raw = json.dumps({key: body[key] for key in ("name", "prompt")}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class LiveVoiceService:
    def __init__(self, root=None, *, transport=None):
        base = Path(__file__).resolve().parents[1] / "outputs/user-live-voices"
        self.root = Path(root or os.getenv("MINDMATE_LIVE_VOICE_ROOT", str(base))).resolve()
        self._transport = transport  # MockTransport in tests; no HTTP on construction.
        self._jobs = set()
        self._closing = False

    def _path(self, *parts):
        path = self.root.joinpath(*parts)
        try:
            path.resolve().relative_to(self.root)
            cursor = path
            while cursor != self.root:
                if cursor.is_symlink() or (hasattr(cursor, "is_junction") and cursor.is_junction()):
                    raise ValueError()
                cursor = cursor.parent
        except (ValueError, OSError):
            raise LiveVoiceError(503, "live_voice_storage_error") from None
        return path

    def _directory(self, user_id, request_id):
        return self._path(_owner(user_id), _request_id(request_id))

    @contextmanager
    def _file_lock(self, lock_path):
        # This lock file is never replaced or deleted, including after deletion
        # of the remote voice. OS locks release on process exit, unlike PID files.
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        acquired = False
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise _Busy() from None
                raise
            acquired = True
            yield
        finally:
            try:
                if acquired:
                    os.lseek(fd, 0, os.SEEK_SET)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    @contextmanager
    def _locked(self, user_id, request_id, *, create=False):
        directory = self._directory(user_id, request_id)
        if create:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif not directory.is_dir():
            raise LiveVoiceError(404, "live_voice_request_not_found")
        with self._file_lock(self._path(_owner(user_id), _request_id(request_id), "operation.lock")):
            yield

    @contextmanager
    def _account_locked(self, user_id):
        with self._file_lock(self._path(_owner(user_id), "account.lock")):
            yield

    def _read(self, user_id, request_id):
        request_id = _request_id(request_id)
        path = self._path(_owner(user_id), request_id, "meta.json")
        try:
            if path.stat().st_size > 32768:
                raise ValueError()
            value = json.loads(path.read_text("utf-8"))
            if (not isinstance(value, dict) or value.get("schema") != 1
                    or value.get("owner") != _owner(user_id) or value.get("request_id") != request_id
                    or value.get("status") not in _STATES):
                raise ValueError()
            _body({key: value[key] for key in ("request_id", "name", "prompt")})
            if value.get("fingerprint") != _fingerprint(value):
                raise ValueError()
            voice_id = value.get("voice_id")
            if voice_id is not None and (not isinstance(voice_id, str) or not _VOICE_ID.fullmatch(voice_id)):
                raise ValueError()
            if value["status"] in {"ready", "deleting", "delete_failed", "delete_unknown", "deleted"} and not voice_id:
                raise ValueError()
            return value
        except FileNotFoundError:
            raise LiveVoiceError(404, "live_voice_request_not_found") from None
        except (OSError, ValueError, UnicodeError, KeyError, TypeError, LiveVoiceError):
            raise LiveVoiceError(503, "live_voice_storage_error") from None

    def _write(self, user_id, meta):
        path = self._path(_owner(user_id), meta["request_id"], "meta.json")
        temporary = self._path(_owner(user_id), meta["request_id"], uuid4().hex + ".tmp")
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(meta, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _public(meta):
        return {key: meta.get(key) for key in _PUBLIC}

    def _recover(self, user_id, meta):
        if meta["status"] not in {"creating", "deleting"}:
            return meta
        try:
            with self._locked(user_id, meta["request_id"]):
                meta = self._read(user_id, meta["request_id"])
                if meta["status"] in {"creating", "deleting"}:
                    deleting = meta["status"] == "deleting"
                    meta.update(status="delete_unknown" if deleting else "outcome_unknown",
                                error="voice_deletion_interrupted" if deleting else "voice_creation_interrupted",
                                updated_at=_now())
                    self._write(user_id, meta)
        except _Busy:
            pass  # A live request owns the operation; do not mark it interrupted.
        return meta

    def get_request(self, user_id, request_id):
        return self._public(self._recover(user_id, self._read(user_id, request_id)))

    def list(self, user_id):
        directory = self._path(_owner(user_id))
        records = []
        if directory.exists():
            for path in directory.iterdir():
                if _REQUEST_ID.fullmatch(path.name) and path.is_dir():
                    try:
                        records.append(self.get_request(user_id, path.name))
                    except LiveVoiceError as exc:
                        if exc.status_code != 404:
                            raise
        records.sort(key=lambda item: item["created_at"], reverse=True)
        return {"voices": [item for item in records if item["voice_id"] and item["status"] != "deleted"],
                "requests": [item for item in records if not item["voice_id"]], "limits": dict(LIMITS)}

    def _find(self, user_id, voice_id):
        if not isinstance(voice_id, str) or not _VOICE_ID.fullmatch(voice_id):
            raise LiveVoiceError(404, "live_voice_not_found")
        directory = self._path(_owner(user_id))
        if directory.exists():
            for path in directory.iterdir():
                if _REQUEST_ID.fullmatch(path.name) and path.is_dir():
                    try:
                        meta = self._read(user_id, path.name)
                    except LiveVoiceError as exc:
                        if exc.status_code == 404:
                            continue
                        raise
                    if meta.get("voice_id") == voice_id:
                        return self._recover(user_id, meta)
        raise LiveVoiceError(404, "live_voice_not_found")

    def resolve_voice(self, user_id, voice_id):
        meta = self._find(user_id, voice_id)
        if meta["status"] != "ready":
            raise LiveVoiceError(409, "live_voice_not_ready")
        return {key: meta[key] for key in ("voice_id", "name", "prompt")}

    @staticmethod
    def _key():
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if not key:
            raise LiveVoiceError(503, "live_voice_not_configured")
        return key

    async def _request(self, method, path="", *, body=None):
        # No retry transport, no redirects or environment proxy. A timed-out
        # POST may already have created a voice, so retrying can exhaust slots.
        async with httpx.AsyncClient(transport=self._transport, follow_redirects=False, trust_env=False,
                                     timeout=httpx.Timeout(PROVIDER_TIMEOUT, connect=10, pool=10)) as client:
            return await asyncio.wait_for(client.request(method, VOICE_URL + path, json=body,
                                          headers={"Authorization": "Bearer " + self._key()}), PROVIDER_TIMEOUT)

    async def _create_locked(self, user_id, body, on_started):
        request_id = body["request_id"]
        try:
            existing = self._read(user_id, request_id)
        except LiveVoiceError as exc:
            if exc.status_code != 404:
                raise
        else:
            if existing["fingerprint"] != _fingerprint(body):
                raise LiveVoiceError(409, "voice_request_id_conflict")
            if existing["status"] == "creating":
                existing.update(status="outcome_unknown", error="voice_creation_interrupted", updated_at=_now())
                self._write(user_id, existing)
            return self._public(existing)
        self._key()  # No pending record when the server is not configured.
        meta = {"schema": 1, "owner": _owner(user_id), **body, "fingerprint": _fingerprint(body),
                "voice_id": None, "status": "creating", "created_at": _now(), "updated_at": _now(), "error": None}
        # The account lock makes slot reservation atomic across processes.
        with self._account_locked(user_id):
            existing = self.list(user_id)
            reservations = existing["voices"] + existing["requests"]
            if sum(item["status"] not in {"failed", "deleted"} for item in reservations) >= LIMITS["max_voices"]:
                raise LiveVoiceError(409, "live_voice_limit_reached")
            if any(item["status"] == "creating" for item in reservations):
                raise LiveVoiceError(409, "voice_creation_in_progress")
            self._write(user_id, meta)  # Durable intent before any remote creation.
        on_started(self._public(meta))
        status, error = "outcome_unknown", "voice_creation_unconfirmed"
        try:
            response = await self._request("POST", body={"type": "prompt", "model": "auto",
                                                         "name": body["name"], "prompt": body["prompt"]})
            if 400 <= response.status_code < 500 and response.status_code != 408:
                status, error = "failed", "voice_creation_limited" if response.status_code == 429 else "voice_creation_rejected"
            elif response.status_code == 200 and len(response.content) <= 65536:
                result = response.json()
                voice_id = result.get("id") if isinstance(result, dict) else None
                if (isinstance(voice_id, str) and _VOICE_ID.fullmatch(voice_id)
                        and result.get("type") == "prompt" and result.get("object") == "audio.voice"):
                    meta["voice_id"] = voice_id
                    status, error = "ready", None
        except asyncio.CancelledError:
            meta.update(status="outcome_unknown", error="voice_creation_interrupted", updated_at=_now())
            self._write(user_id, meta)
            raise
        except (httpx.HTTPError, ValueError, TimeoutError):
            pass  # Never expose provider response bodies or automatically retry.
        meta.update(status=status, error=error, updated_at=_now())
        self._write(user_id, meta)  # Failure here must not return a ready voice.
        return self._public(meta)

    async def _create(self, user_id, body, on_started):
        body = _body(body)
        try:
            with self._locked(user_id, body["request_id"], create=True):
                return await self._create_locked(user_id, body, on_started)
        except _Busy:
            try:
                meta = self._read(user_id, body["request_id"])
            except LiveVoiceError as exc:
                if exc.status_code == 404:
                    raise LiveVoiceError(409, "voice_request_in_progress") from None
                raise
            if meta["fingerprint"] != _fingerprint(body):
                raise LiveVoiceError(409, "voice_request_id_conflict")
            return self._public(meta)

    async def start(self):
        # Interrupted records are recovered lazily under their OS lock on the
        # first authenticated lookup/reservation, never by resubmitting a POST.
        self._closing = False

    def _track(self, task):
        self._jobs.add(task)
        def finished(done):
            self._jobs.discard(done)
            if not done.cancelled():
                done.exception()  # Observe failures after an HTTP client leaves.
        task.add_done_callback(finished)
        return task

    async def submit(self, user_id, body):
        if self._closing:
            raise LiveVoiceError(503, "live_voice_service_stopping")
        body = _body(body)
        _owner(user_id)
        started = asyncio.get_running_loop().create_future()
        # Observe an exception even if the submitting HTTP request disconnects.
        started.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        def on_started(meta):
            if not started.done():
                started.set_result((meta, True))
        task = self._track(asyncio.create_task(self._create(user_id, body, on_started)))
        def completed(done):
            if started.done():
                return
            if done.cancelled():
                started.cancel()
            elif done.exception() is not None:
                started.set_exception(done.exception())
            else:
                started.set_result((done.result(), False))
        task.add_done_callback(completed)
        # Client disconnects must not cancel remote creation after it was sent.
        return await asyncio.shield(started)

    async def shutdown(self):
        self._closing = True
        jobs = set(self._jobs)
        if jobs:
            _, pending = await asyncio.wait(jobs, timeout=SHUTDOWN_TIMEOUT)
            for task in pending:
                task.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    async def _delete(self, user_id, voice_id):
        meta = self._find(user_id, voice_id)
        try:
            with self._locked(user_id, meta["request_id"]):
                meta = self._read(user_id, meta["request_id"])
                if meta["status"] == "deleted":
                    return {**self._public(meta), "deleted": True}
                self._key()
                meta.update(status="deleting", error=None, updated_at=_now())
                self._write(user_id, meta)
                deleted = False
                status, error, http_status = "delete_unknown", "voice_deletion_unconfirmed", 502
                try:
                    response = await self._request("DELETE", "/" + voice_id)
                    if response.status_code == 200 and len(response.content) <= 65536:
                        result = response.json()
                        deleted = (isinstance(result, dict) and result.get("id") == voice_id
                                   and result.get("deleted") is True and result.get("object") == "audio.voice.deleted")
                    elif 400 <= response.status_code < 500:
                        status = "delete_failed"
                except asyncio.CancelledError:
                    meta.update(status="delete_unknown", error="voice_deletion_interrupted", updated_at=_now())
                    self._write(user_id, meta)
                    raise
                except (httpx.TimeoutException, TimeoutError):
                    http_status = 504
                except (httpx.HTTPError, ValueError):
                    pass
                meta.update(status="deleted" if deleted else status,
                            error=None if deleted else error, updated_at=_now())
                self._write(user_id, meta)
                if not deleted:
                    raise LiveVoiceError(http_status, error)
                return {**self._public(meta), "deleted": True}
        except _Busy:
            raise LiveVoiceError(409, "voice_request_in_progress") from None

    async def delete(self, user_id, voice_id):
        if self._closing:
            raise LiveVoiceError(503, "live_voice_service_stopping")
        task = self._track(asyncio.create_task(self._delete(user_id, voice_id)))
        return await asyncio.shield(task)


def create_router(authenticate, *, service=None, authorize_create=None):
    service = service or LiveVoiceService()
    router = APIRouter(prefix="/users/{user_id}/live/voices", tags=["live-voices"],
                       dependencies=[Depends(authenticate)])
    router.live_voice_service = service
    router.add_event_handler("startup", service.start)
    router.add_event_handler("shutdown", service.shutdown)

    async def invoke(method, *args):
        try:
            if inspect.iscoroutinefunction(method):
                return await method(*args)
            return await asyncio.to_thread(method, *args)
        except LiveVoiceError as exc:
            raise HTTPException(exc.status_code, exc.code) from None
        except OSError:
            raise HTTPException(503, "live_voice_storage_error") from None

    @router.get("")
    async def listing(user_id: str, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return await invoke(service.list, user_id)

    @router.get("/requests/{request_id}")
    async def request_status(user_id: str, request_id: str, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return await invoke(service.get_request, user_id, request_id)

    @router.post("")
    async def create(user_id: str, request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 32768:
                raise HTTPException(413, "live_voice_request_too_large")
            raw.extend(chunk)
        try:
            def pairs(items):
                result = {}
                for key, value in items:
                    if key in result:
                        raise ValueError()
                    result[key] = value
                return result
            body = json.loads(raw, object_pairs_hook=pairs)
        except (ValueError, UnicodeError, RecursionError):
            raise HTTPException(422, "invalid_voice_request") from None
        # Validate before the optional creation permission check. Reads and
        # deletes require ownership authentication but don't enroll new voices.
        body = await invoke(_body, body)
        if authorize_create is not None:
            result = (await authorize_create(user_id) if inspect.iscoroutinefunction(authorize_create)
                      else await asyncio.to_thread(authorize_create, user_id))
            if inspect.isawaitable(result):
                result = await result
            if result is False:
                raise HTTPException(403, "live_voice_creation_not_enabled")
        result, is_new = await invoke(service.submit, user_id, body)
        response.status_code = 202 if is_new else 200
        return result

    @router.delete("/{voice_id}")
    async def delete(user_id: str, voice_id: str, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return await invoke(service.delete, user_id, voice_id)

    return router
