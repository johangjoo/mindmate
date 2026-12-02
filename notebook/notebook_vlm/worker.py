"""Outbound VLM worker. Payloads remain in memory; state contains no request data."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import logging
import math
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import httpx
from dotenv import dotenv_values
from websockets.asyncio.client import connect

PROJECT = Path(__file__).resolve().parents[1]
MAX_REQUEST = 4_194_304
MAX_MESSAGE = MAX_REQUEST + 4096
MAX_RESPONSE = 65_536
MAX_RESULT = MAX_RESPONSE + 4096
ALLOWED_PATHS = frozenset(('/v1/intent', '/v1/benchmark'))
ALLOWED_STATUS = frozenset((200, 413, 422, 429, 503, 502))
UUID_TEXT = re.compile(r'(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\Z')


class ProtocolError(ValueError):
    pass


class PayloadTooLarge(ProtocolError):
    pass


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError('duplicate_key')
        result[key] = value
    return result


def finite_tree(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ProtocolError('nonfinite_json')
    if isinstance(value, dict):
        for item in value.values():
            finite_tree(item)
    elif isinstance(value, list):
        for item in value:
            finite_tree(item)


def parse_object(raw, limit):
    try:
        if isinstance(raw, str):
            raw = raw.encode('utf-8')
        if not isinstance(raw, bytes):
            raise ProtocolError('invalid_json')
        if len(raw) > limit:
            raise PayloadTooLarge('message_too_large')
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ProtocolError('nonfinite_json')))
        if not isinstance(value, dict):
            raise ProtocolError('object_required')
        finite_tree(value)
        return value
    except (UnicodeError, ValueError, TypeError, RecursionError) as error:
        if isinstance(error, ProtocolError):
            raise
        raise ProtocolError('invalid_json') from None


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def valid_uuid(value):
    if not isinstance(value, str) or not UUID_TEXT.fullmatch(value):
        return False
    try:
        UUID(value)
        return True
    except ValueError:
        return False


def validate_hello(value):
    if set(value) != {'type', 'protocol', 'connection_id', 'heartbeat_interval_s',
                      'max_request_bytes', 'request_timeout_s'}:
        raise ProtocolError('invalid_hello')
    if (value['type'] != 'hello' or type(value['protocol']) is not int or value['protocol'] != 1
            or not valid_uuid(value['connection_id'])
            or type(value['heartbeat_interval_s']) not in (int, float) or value['heartbeat_interval_s'] != 3
            or type(value['max_request_bytes']) is not int or value['max_request_bytes'] != MAX_REQUEST
            or type(value['request_timeout_s']) not in (int, float) or value['request_timeout_s'] != 85):
        raise ProtocolError('invalid_hello')


def validate_job(value):
    if set(value) != {'type', 'job_id', 'path', 'payload', 'timeout_s'}:
        raise ProtocolError('invalid_job')
    if value['type'] != 'job' or not valid_uuid(value['job_id']) or value['path'] not in ALLOWED_PATHS:
        raise ProtocolError('invalid_job')
    if not isinstance(value['payload'], dict):
        raise ProtocolError('invalid_payload')
    timeout = value['timeout_s']
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 85:
        raise ProtocolError('invalid_timeout')
    if len(encode(value['payload']).encode('utf-8')) > MAX_REQUEST:
        raise PayloadTooLarge('payload_too_large')


def websocket_url(origin):
    if not isinstance(origin, str) or any(character.isspace() or ord(character) < 32 for character in origin):
        raise ValueError('invalid_public_origin')
    parsed = urlsplit(origin)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError('invalid_public_origin') from None
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or parsed.path not in ('', '/')
            or port is not None and not 1 <= port <= 65535):
        raise ValueError('invalid_public_origin')
    return urlunsplit(('wss', parsed.netloc, '/internal/vlm/worker', '', ''))


def read_token(path):
    raw = path.read_bytes()
    if len(raw) > 1024:
        raise ValueError('invalid_token_file')
    value = raw.decode('ascii').strip()
    if not 32 <= len(value) <= 512 or any(not 33 <= ord(character) <= 126 for character in value):
        raise ValueError('invalid_token_file')
    return value


@dataclass(frozen=True)
class Configuration:
    url: str = field(repr=False)
    worker_token: str = field(repr=False)
    local_token: str = field(repr=False)
    state_path: Path
    stop_path: Path

    @classmethod
    def load(cls, project=PROJECT):
        settings = dotenv_values(project / '.env')
        origin = os.environ.get('MINDMATE_SERVER_URL', settings.get('MINDMATE_SERVER_URL', ''))
        root = project / 'outputs/t080'
        worker_token = read_token(root / 'worker-token.txt')
        local_token = read_token(project / 'outputs/t079/local-token.txt')
        if worker_token == local_token:
            raise ValueError('tokens_must_be_distinct')
        return cls(websocket_url(origin), worker_token, local_token, root / 'worker-state.json', root / 'worker-stop.json')


class NoRedirectConnect(connect):
    def process_redirect(self, exception):
        # Never disclose the Authorization header to a Location target, including same-origin.
        return exception


@dataclass
class BackendResult:
    status_code: int
    body: dict = field(repr=False)
    uncertain: bool = False


def generic_result(status, detail, *, uncertain=False):
    return BackendResult(status, {'detail': detail}, uncertain)


class LocalBackend:
    def __init__(self, token, *, transport=None):
        self.client = httpx.AsyncClient(base_url='http://127.0.0.1:18770',
                                       headers={'Authorization': 'Bearer ' + token},
                                       trust_env=False, follow_redirects=False,
                                       timeout=3, transport=transport,
                                       limits=httpx.Limits(max_connections=4, max_keepalive_connections=4))

    async def close(self):
        await self.client.aclose()

    async def _body(self, response, limit):
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > limit:
                raise PayloadTooLarge('response_too_large')
            data.extend(chunk)
        return parse_object(bytes(data), limit)

    async def health(self):
        try:
            async with asyncio.timeout(3):
                async with self.client.stream('GET', '/health', timeout=3) as response:
                    if response.status_code != 200:
                        return 'unavailable', True
                    value = await self._body(response, 8192)
            if value.get('status') not in ('ready', 'not_loaded') or type(value.get('busy')) is not bool:
                return 'unavailable', True
            return value['status'], value['busy']
        except (httpx.HTTPError, TimeoutError, ProtocolError):
            return 'unavailable', True

    async def execute(self, path, payload, timeout_s):
        # This method also enforces the fixed path when called outside Worker.
        if path not in ALLOWED_PATHS:
            return generic_result(422, 'invalid_job')
        try:
            async with asyncio.timeout(timeout_s):
                async with self.client.stream('POST', path, content=encode(payload).encode('utf-8'),
                                              headers={'Content-Type': 'application/json'},
                                              timeout=httpx.Timeout(timeout_s, connect=min(5, timeout_s))) as response:
                    body = await self._body(response, MAX_RESPONSE)
                    if response.status_code not in ALLOWED_STATUS:
                        return generic_result(502, 'invalid_backend_response', uncertain=True)
                    return BackendResult(response.status_code, body)
        except (httpx.HTTPError, TimeoutError, ProtocolError, ValueError):
            # Closing a timed-out HTTP stream doesn't prove the server's shielded GPU work ended.
            return generic_result(502, 'backend_request_failed', uncertain=True)


class Worker:
    def __init__(self, configuration, backend, *, connector=NoRedirectConnect,
                 instance_id=None, heartbeat_s=3, state_s=2, stop_poll_s=.25,
                 reconnect_s=1, reconnect_max_s=15, drain_poll_s=.5):
        self.config = configuration
        self.backend = backend
        self.connector = connector
        self.instance_id = instance_id or str(uuid4())
        self.heartbeat_s, self.state_s, self.stop_poll_s = heartbeat_s, state_s, stop_poll_s
        self.reconnect_s, self.reconnect_max_s, self.drain_poll_s = reconnect_s, reconnect_max_s, drain_poll_s
        self.stop = asyncio.Event()
        self.heartbeat_now = asyncio.Event()
        self.send_lock = asyncio.Lock()
        self.health_lock = asyncio.Lock()
        self.connected = False
        self.backend_status, self.backend_busy = 'unavailable', True
        self.phase, self.error_code = 'starting', None
        self.active_job = False
        self.uncertain = False
        self.ws = None
        self.jobs = set()
        self.seen = set()
        self.logger = logging.Logger('notebook_vlm.transport', logging.CRITICAL + 1)
        self.logger.propagate = False
        self.logger.addHandler(logging.NullHandler())

    def state(self):
        phase = self.phase
        if phase not in ('stopped', 'error'):
            if self.stop.is_set():
                phase = 'draining'
            elif self.active_job or self.uncertain:
                phase = 'busy' if self.connected else 'draining'
            elif self.connected:
                phase = 'ready' if self.backend_status == 'ready' and not self.backend_busy else 'connecting'
        return dict(schema=1, instance_id=self.instance_id, pid=os.getpid(), phase=phase,
                    connected=self.connected, backend_status=self.backend_status,
                    backend_busy=bool(self.backend_busy or self.active_job or self.uncertain),
                    updated_at=time.time(), active_job=self.active_job, error_code=self.error_code)

    def publish(self):
        path = self.config.state_path
        temporary = path.with_name(path.name + '.' + self.instance_id + '.tmp')
        temporary.write_text(encode(self.state()) + '\n', encoding='utf-8')
        os.replace(temporary, path)

    def request_stop(self):
        self.stop.set()
        self.phase = 'draining'
        self.heartbeat_now.set()

    async def monitor(self):
        last_write = 0
        while True:
            try:
                if self.config.stop_path.is_file():
                    with self.config.stop_path.open('rb') as stream:
                        command = parse_object(stream.read(1025), 1024)
                    if set(command) == {'instance_id'} and command['instance_id'] == self.instance_id:
                        self.request_stop()
            except (OSError, ProtocolError):
                pass
            if time.monotonic() - last_write >= self.state_s:
                try:
                    self.publish()
                except OSError:
                    self.error_code = 'state_write_failed'
                    self.request_stop()
                last_write = time.monotonic()
            await asyncio.sleep(self.stop_poll_s)

    async def refresh_health(self):
        async with self.health_lock:
            try:
                self.backend_status, self.backend_busy = await self.backend.health()
            except Exception:
                self.backend_status, self.backend_busy = 'unavailable', True

    def status_message(self, kind):
        return dict(type=kind, protocol=1,
                    backend_status='unavailable' if self.stop.is_set() else self.backend_status,
                    backend_busy=bool(self.backend_busy or self.active_job or self.uncertain))

    async def send(self, ws, message):
        serialized = encode(message)
        if len(serialized.encode('utf-8')) > MAX_RESULT:
            raise ProtocolError('outgoing_message_too_large')
        async with self.send_lock:
            async with asyncio.timeout(5):
                await ws.send(serialized)

    async def send_status(self, ws, kind):
        # Resolve availability after waiting for the writer, never queue an old busy/idle snapshot.
        async with self.send_lock:
            async with asyncio.timeout(5):
                await ws.send(encode(self.status_message(kind)))

    async def heartbeat(self, ws):
        while True:
            await self.refresh_health()
            await self.send_status(ws, 'heartbeat')
            try:
                await asyncio.wait_for(self.heartbeat_now.wait(), self.heartbeat_s)
            except TimeoutError:
                pass
            self.heartbeat_now.clear()

    async def wait_backend_idle(self):
        self.uncertain = True
        while True:
            await self.refresh_health()
            if self.backend_status in ('ready', 'not_loaded') and self.backend_busy is False:
                self.uncertain = False
                return
            await asyncio.sleep(self.drain_poll_s)

    async def shield_until_done(self, task):
        while True:
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.cancelled():
                    raise
                self.request_stop()

    async def perform_job(self, ws, job):
        result = generic_result(502, 'backend_request_failed', uncertain=True)
        released = False
        try:
            execution = asyncio.create_task(self.backend.execute(job['path'], job['payload'], job['timeout_s']))
            result = await self.shield_until_done(execution)
        except Exception:
            pass
        try:
            if result.uncertain:
                await self.shield_until_done(asyncio.create_task(self.wait_backend_idle()))
            else:
                await self.refresh_health()
            if self.connected and self.ws is ws:
                message = dict(type='result', job_id=job['job_id'], status_code=result.status_code, body=result.body)
                serialized = encode(message)
                if len(serialized.encode('utf-8')) > MAX_RESULT:
                    serialized = encode(dict(type='result', job_id=job['job_id'], status_code=502,
                                             body={'detail': 'invalid_backend_response'}))
                # No health round trip between the result and the fresh availability update.
                async with self.send_lock:
                    async with asyncio.timeout(5):
                        await ws.send(serialized)
                        self.active_job = False
                        released = True
                        await ws.send(encode(self.status_message('heartbeat')))
        except Exception:
            self.error_code = 'result_delivery_failed'
            try:
                await ws.close()
            except Exception:
                pass
        finally:
            if not released:
                self.active_job = False
            # The job payload is never stored in state, journals or log messages.
            self.heartbeat_now.set()

    async def receive(self, ws):
        while not self.stop.is_set():
            value = parse_object(await ws.recv(), MAX_MESSAGE)
            if value.get('type') != 'job' or not valid_uuid(value.get('job_id')):
                raise ProtocolError('invalid_job')
            job_id = value['job_id']
            if job_id in self.seen:
                continue
            # Retain only UUIDs, never response bodies. No duplicate is rerun during this process lifetime.
            self.seen.add(job_id)
            try:
                validate_job(value)
            except (ProtocolError, TypeError, ValueError) as error:
                code = 413 if isinstance(error, PayloadTooLarge) else 422
                await self.send(ws, dict(type='result', job_id=job_id, status_code=code, body={'detail': 'invalid_job'}))
                continue
            if self.stop.is_set() or self.backend_status != 'ready':
                await self.send(ws, dict(type='result', job_id=job_id, status_code=503, body={'detail': 'worker_unavailable'}))
                continue
            if self.active_job or self.uncertain or self.backend_busy:
                await self.send(ws, dict(type='result', job_id=job_id, status_code=429, body={'detail': 'worker_busy'}))
                continue
            self.active_job = True
            task = asyncio.create_task(self.perform_job(ws, value))
            self.jobs.add(task)
            task.add_done_callback(self.jobs.discard)
            self.heartbeat_now.set()

    async def drain_jobs(self):
        while self.jobs:
            task = asyncio.gather(*tuple(self.jobs), return_exceptions=True)
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    self.request_stop()

    async def session(self, ws):
        async with asyncio.timeout(10):
            validate_hello(parse_object(await ws.recv(), 4096))
        self.ws, self.connected = ws, True
        self.error_code = None
        await self.refresh_health()
        await self.send_status(ws, 'ready')
        tasks = [asyncio.create_task(self.receive(ws)), asyncio.create_task(self.heartbeat(ws))]
        stop_task = asyncio.create_task(self.stop.wait())
        try:
            finished, _ = await asyncio.wait([*tasks, stop_task], return_when=asyncio.FIRST_COMPLETED)
            if stop_task not in finished:
                for task in finished:
                    task.result()
        except asyncio.CancelledError:
            self.request_stop()
        finally:
            # Cancel only transport loops. GPU HTTP tasks are shielded and fully drained separately.
            if not self.stop.is_set():
                self.connected = False
            tasks[0].cancel()
            stop_task.cancel()
            if self.stop.is_set() and self.connected:
                try:
                    await self.send_status(ws, 'heartbeat')
                except Exception:
                    self.connected = False
            if not self.connected:
                tasks[1].cancel()
            await self.drain_jobs()
            tasks[1].cancel()
            await asyncio.gather(*tasks, stop_task, return_exceptions=True)
            self.connected, self.ws = False, None

    async def run(self):
        self.config.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.publish()
        monitor = asyncio.create_task(self.monitor())
        delay = self.reconnect_s
        try:
            while not self.stop.is_set():
                self.phase = 'connecting'
                try:
                    async with self.connector(self.config.url,
                                              additional_headers={'Authorization': 'Bearer ' + self.config.worker_token},
                                              proxy=None, max_size=MAX_MESSAGE, max_queue=2,
                                              open_timeout=10, close_timeout=3,
                                              ping_interval=20, ping_timeout=20,
                                              logger=self.logger) as ws:
                        await self.session(ws)
                    delay = self.reconnect_s
                except asyncio.CancelledError:
                    self.request_stop()
                except ProtocolError:
                    self.error_code = 'protocol_error'
                except Exception:
                    self.error_code = 'connection_failed'
                finally:
                    self.connected, self.ws = False, None
                    await self.drain_jobs()
                if not self.stop.is_set():
                    self.phase = 'backoff'
                    try:
                        await asyncio.wait_for(self.stop.wait(), delay)
                    except TimeoutError:
                        pass
                    delay = min(self.reconnect_max_s, delay * 2)
        except asyncio.CancelledError:
            self.request_stop()
            await self.drain_jobs()
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            self.connected, self.phase = False, 'stopped'
            self.publish()


async def main():
    instance_id = str(uuid4())
    backend = None
    try:
        configuration = Configuration.load()
        backend = LocalBackend(configuration.local_token)
        await Worker(configuration, backend, instance_id=instance_id).run()
        return 0
    except Exception:
        # No exception repr/traceback: transport errors may contain private URLs or headers.
        root = PROJECT / 'outputs/t080'
        root.mkdir(parents=True, exist_ok=True)
        data = dict(schema=1, instance_id=instance_id, pid=os.getpid(), phase='error', connected=False,
                    backend_status='unavailable', backend_busy=False, updated_at=time.time(),
                    active_job=False, error_code='worker_start_failed')
        temporary = root / ('worker-state.' + instance_id + '.tmp')
        temporary.write_text(encode(data) + '\n', encoding='utf-8')
        os.replace(temporary, root / 'worker-state.json')
        return 1
    finally:
        if backend is not None:
            await backend.close()


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
