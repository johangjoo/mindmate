"""Single outbound notebook connection; no images or model output are persisted."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import secrets
import time
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from proactive.intent_protocol import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, unique_pairs

PROTOCOL = 1
HEARTBEAT_SECONDS = 3
HEARTBEAT_TIMEOUT = 15
REQUEST_TIMEOUT = 85
MAX_WORKER_MESSAGE = MAX_RESPONSE_BYTES + 4096
PATHS = frozenset(('/v1/intent', '/v1/benchmark'))
STATUSES = frozenset((200, 413, 422, 429, 502, 503))


class WorkerUnavailable(Exception):
    pass


def configured_mode():
    mode = os.getenv('MINDMATE_VLM_MODE', 'local').strip().lower()
    if mode not in ('local', 'worker'):
        raise ValueError('Invalid MINDMATE_VLM_MODE')
    return mode


def authorized(header):
    try:
        token = Path(os.getenv('MINDMATE_VLM_WORKER_TOKEN_FILE',
                               'outputs/vlm-worker/token.txt')).read_text(encoding='utf-8').strip()
        return len(token) >= 32 and secrets.compare_digest((header or '').encode('utf-8'),
                                                          ('Bearer '+token).encode('utf-8'))
    except (OSError, UnicodeError):
        return False


@dataclass
class Pending:
    job_id: str
    future: asyncio.Future


@dataclass
class Session:
    socket: WebSocket
    connection_id: str = field(default_factory=lambda: uuid4().hex)
    last_seen: float = field(default_factory=time.monotonic)
    backend_status: str = 'not_loaded'
    backend_busy: bool = False
    greeted: bool = False
    pending: Pending | None = None
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class WorkerBroker:
    def __init__(self, *, request_timeout=REQUEST_TIMEOUT, heartbeat_timeout=HEARTBEAT_TIMEOUT):
        self.session: Session | None = None
        self.request_timeout = request_timeout
        self.heartbeat_timeout = heartbeat_timeout
        self.completed_jobs = 0

    def health(self):
        session = self.session
        connected = bool(session and session.greeted and
                         time.monotonic()-session.last_seen < self.heartbeat_timeout)
        return dict(status=session.backend_status if connected else 'unavailable',
                    busy=bool(session and (session.pending or session.backend_busy)),
                    backend='notebook', connected=connected,
                    completed_jobs=self.completed_jobs)

    def detach(self, session):
        if self.session is session:
            self.session = None
        pending = session.pending
        if pending and not pending.future.done():
            pending.future.set_exception(WorkerUnavailable('Vision worker disconnected'))

    async def _send(self, session, message):
        async with session.send_lock:
            await asyncio.wait_for(session.socket.send_json(message), timeout=5)

    async def infer(self, path, payload):
        if path not in PATHS or not isinstance(payload, dict):
            raise ValueError('Invalid worker request')
        if len(json.dumps(payload, ensure_ascii=False).encode('utf-8')) > MAX_REQUEST_BYTES:
            raise ValueError('Worker request too large')
        session = self.session
        health = self.health()
        if not session or not health['connected'] or health['status'] != 'ready' or health['busy']:
            raise WorkerUnavailable('Vision worker is offline, loading or busy')
        future = asyncio.get_running_loop().create_future()
        # Retrieve eventual failures even if the original HTTP caller has gone away.
        future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
        pending = Pending(uuid4().hex, future)
        session.pending = pending  # Reserve before the first await, including WS send.
        started = time.perf_counter()
        try:
            await self._send(session, dict(type='job', job_id=pending.job_id, path=path,
                                          payload=payload, timeout_s=self.request_timeout))
        except BaseException as exc:
            # A partial send may have started GPU work; never reissue this job.
            self.detach(session)
            try:
                await session.socket.close(code=1011)
            except Exception:
                pass
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise WorkerUnavailable('Vision worker send failed') from None
        try:
            code, body = await asyncio.wait_for(asyncio.shield(future), self.request_timeout)
        except asyncio.TimeoutError:
            # Keep the reservation until a matching result or disconnection.
            raise WorkerUnavailable('Vision worker request timed out') from None
        # Cancellation deliberately leaves session.pending alive for GPU draining.
        return code, body, time.perf_counter()-started

    def consume(self, session, message):
        if not isinstance(message, dict):
            raise ValueError('Invalid worker message')
        kind = message.get('type')
        if kind in ('ready', 'heartbeat'):
            if message.get('protocol') != PROTOCOL or type(message.get('protocol')) is not int:
                raise ValueError('Invalid protocol')
            if not session.greeted and kind != 'ready':
                raise ValueError('Worker must announce readiness')
            state, busy = message.get('backend_status'), message.get('backend_busy')
            if state not in ('ready', 'not_loaded', 'unavailable') or type(busy) is not bool:
                raise ValueError('Invalid worker health')
            session.backend_status, session.backend_busy = state, busy
            session.greeted = True
        elif kind == 'result':
            pending = session.pending
            if not session.greeted or not pending or message.get('job_id') != pending.job_id:
                raise ValueError('Unexpected result')
            code, body = message.get('status_code'), message.get('body')
            if type(code) is not int or code not in STATUSES or not isinstance(body, dict):
                raise ValueError('Invalid worker response')
            encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
            if len(encoded) > MAX_RESPONSE_BYTES:
                raise ValueError('Worker response too large')
            session.pending = None
            self.completed_jobs += 1
            if not pending.future.done():
                pending.future.set_result((code, body))
        else:
            raise ValueError('Unknown worker message')
        session.last_seen = time.monotonic()

    async def connect(self, socket):
        if self.session is not None:
            await socket.close(code=1008)
            return
        session = Session(socket)
        self.session = session
        try:
            await socket.accept()
            await self._send(session, dict(type='hello', protocol=PROTOCOL,
                connection_id=session.connection_id, heartbeat_interval_s=HEARTBEAT_SECONDS,
                max_request_bytes=MAX_REQUEST_BYTES, request_timeout_s=self.request_timeout))
            while self.session is session:
                raw = await asyncio.wait_for(socket.receive_text(), self.heartbeat_timeout)
                if len(raw.encode('utf-8')) > MAX_WORKER_MESSAGE:
                    raise ValueError('Worker message too large')
                message = json.loads(raw, object_pairs_hook=unique_pairs,
                                     parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
                self.consume(session, message)
        except (WebSocketDisconnect, asyncio.CancelledError):
            raise
        except (ValueError, TypeError, KeyError, RuntimeError, asyncio.TimeoutError, OSError):
            try:
                await socket.close(code=1011)
            except Exception:
                pass
        finally:
            self.detach(session)


def create_worker_router(broker):
    router = APIRouter()

    @router.websocket('/internal/vlm/worker')
    async def worker(socket: WebSocket):
        try:
            enabled = configured_mode() == 'worker'
        except ValueError:
            enabled = False
        if not enabled or not authorized(socket.headers.get('authorization')):
            await socket.close(code=1008)
            return
        try:
            await broker.connect(socket)
        except WebSocketDisconnect:
            pass

    @router.get('/internal/vlm/worker/health', include_in_schema=False)
    async def health(request: Request):
        if not authorized(request.headers.get('authorization')):
            raise HTTPException(401, 'Worker authentication required')
        return broker.health()

    return router
