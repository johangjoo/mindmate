"""Offline transport/lifecycle tests. No real sockets, model, camera or credentials."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

from notebook_vlm.worker import (
    BackendResult, Configuration, LocalBackend, MAX_REQUEST, MAX_RESPONSE,
    NoRedirectConnect, PayloadTooLarge, ProtocolError, Worker, encode,
    parse_object, validate_hello, validate_job, websocket_url,
)


def hello(**changes):
    data = dict(type='hello', protocol=1, connection_id=str(uuid4()),
                heartbeat_interval_s=3, max_request_bytes=MAX_REQUEST, request_timeout_s=85)
    data.update(changes)
    return data


def job(**changes):
    data = dict(type='job', job_id=str(uuid4()), path='/v1/benchmark',
                payload={'variant': 'v2_legacy', 'frames': [{'jpeg': 'PRIVATE_IMAGE', 'timestamp': 10}]}, timeout_s=85)
    data.update(changes)
    return data


class FakeSocket:
    def __init__(self, greeting=None):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        self.feed(hello() if greeting is None else greeting)

    def feed(self, data):
        self.incoming.put_nowait(encode(data) if isinstance(data, dict) else data)

    async def recv(self):
        value = await self.incoming.get()
        if isinstance(value, Exception):
            raise value
        return value

    async def send(self, data):
        if self.closed:
            raise ConnectionError('PRIVATE_DISCONNECTED_URL')
        self.sent.append(json.loads(data))

    async def close(self):
        self.closed = True
        self.feed(ConnectionError('PRIVATE_DISCONNECTED_URL'))


class FakeConnector:
    def __init__(self, *sockets):
        self.sockets = list(sockets)
        self.calls = []

    def __call__(self, url, **options):
        self.calls.append((url, options))
        connector = self

        class Connection:
            async def __aenter__(self):
                if not connector.sockets:
                    raise ConnectionError('PRIVATE_REMOTE_URL')
                result = connector.sockets.pop(0)
                if isinstance(result, Exception):
                    raise result
                self.socket = result
                return result

            async def __aexit__(self, *unused):
                await self.socket.close()

        return Connection()


class FakeBackend:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.idle = asyncio.Event()
        self.idle.set()
        self.executing = False
        self.cancelled = False
        self.calls = []
        self.health_calls = 0
        self.result = BackendResult(200, {'now': 'PRIVATE_ORIGINAL_OBSERVATION', 'valid': True})

    async def health(self):
        self.health_calls += 1
        return 'ready', self.executing or not self.idle.is_set()

    async def execute(self, path, payload, timeout_s):
        self.executing = True
        self.calls.append((path, payload, timeout_s))
        self.started.set()
        try:
            await self.release.wait()
            return self.result
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        finally:
            self.executing = False


class ValidationTests(unittest.TestCase):
    def test_json_duplicate_nonfinite_utf8_type_and_cap(self):
        for value in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}', '{"x":1e999}', '[]', b'\xff'):
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                parse_object(value, 1024)
        with self.assertRaises(PayloadTooLarge):
            parse_object('{"x":"abc"}', 4)

    def test_handshake_and_job_contract(self):
        validate_hello(hello())
        validate_job(job())
        for changes in ({'protocol': True}, {'heartbeat_interval_s': 2}, {'max_request_bytes': 1}, {'request_timeout_s': 86}, {'connection_id': 'bad'}):
            with self.subTest(changes=changes), self.assertRaises(ProtocolError):
                validate_hello(hello(**changes))
        for changes in ({'path': 'http://elsewhere/v1/intent'}, {'path': '/v1/intent?x=1'}, {'payload': []}, {'timeout_s': float('inf')}, {'timeout_s': 86}, {'timeout_s': True}, {'job_id': 'bad'}):
            with self.subTest(changes=changes), self.assertRaises(ProtocolError):
                validate_job(job(**changes))
        with self.assertRaises(PayloadTooLarge):
            validate_job(job(payload={'x': 'a' * MAX_REQUEST}))

    def test_origin_and_no_redirect(self):
        self.assertEqual(websocket_url('https://example.invalid/'), 'wss://example.invalid/internal/vlm/worker')
        for origin in ('http://example.invalid', 'wss://example.invalid', 'https://a:b@example.invalid', 'https://example.invalid?q=1', 'https://example.invalid/#secret', 'https://example.invalid/api', 'https://example.invalid\n', 'https://example.invalid:99999'):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                websocket_url(origin)
        connector = NoRedirectConnect('wss://example.invalid/internal/vlm/worker')
        original = RuntimeError('PRIVATE_REDIRECT_TARGET')
        self.assertIs(connector.process_redirect(original), original)

    def test_config_does_not_need_openai_and_hides_tokens(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'outputs/t080').mkdir(parents=True)
            (root / 'outputs/t079').mkdir(parents=True)
            (root / '.env').write_text('MINDMATE_SERVER_URL=https://example.invalid\n', encoding='utf-8')
            (root / 'outputs/t080/worker-token.txt').write_text('W' * 64, encoding='ascii')
            (root / 'outputs/t079/local-token.txt').write_text('L' * 64, encoding='ascii')
            with patch.dict('os.environ', {}, clear=True):
                config = Configuration.load(root)
            self.assertNotIn('W' * 64, repr(config))
            self.assertNotIn('example.invalid', repr(config))
            self.assertEqual(config.local_token, 'L' * 64)


class LocalBackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_body_payload_and_fixed_auth_preserved(self):
        observed = []

        def handler(request):
            observed.append(request)
            return httpx.Response(200, json={'now': '원문 그대로 PRIVATE', 'past': 'original', 'valid': True})

        backend = LocalBackend('L' * 64, transport=httpx.MockTransport(handler))
        try:
            payload = {'frames': [{'timestamp': 10, 'jpeg': 'UNCHANGED'}], 'request_id': 'same'}
            result = await backend.execute('/v1/benchmark', payload, 85)
            self.assertEqual(result.body['now'], '원문 그대로 PRIVATE')
            self.assertEqual(json.loads(observed[0].content), payload)
            self.assertEqual(observed[0].headers['Authorization'], 'Bearer ' + 'L' * 64)
            self.assertEqual(str(observed[0].url), 'http://127.0.0.1:18770/v1/benchmark')
            blocked = await backend.execute('https://elsewhere.invalid', {}, 1)
            self.assertEqual(blocked.status_code, 422)
            self.assertEqual(len(observed), 1)
        finally:
            await backend.close()

    async def test_bad_backend_bodies_status_and_redirect_are_generic(self):
        responses = [httpx.Response(200, content=b'\xff'), httpx.Response(200, content=b'{"x":1,"x":2}'),
                     httpx.Response(200, content=b'{"x":1e999}'), httpx.Response(200, json=[]),
                     httpx.Response(200, content=encode({'x': 'a' * MAX_RESPONSE}).encode()),
                     httpx.Response(418, json={'PRIVATE': 'original'}),
                     httpx.Response(307, headers={'Location': 'https://private.invalid'}, json={})]
        seen = []

        def handler(request):
            seen.append(request)
            return responses.pop(0)

        backend = LocalBackend('L' * 64, transport=httpx.MockTransport(handler))
        try:
            for _ in range(7):
                result = await backend.execute('/v1/intent', {}, 1)
                self.assertEqual(result.status_code, 502)
                self.assertTrue(result.uncertain)
                self.assertNotIn('PRIVATE', encode(result.body))
            self.assertEqual(len(seen), 7)
        finally:
            await backend.close()

    async def test_health_and_timeout(self):
        def handler(request):
            if request.url.path == '/health':
                return httpx.Response(200, json={'status': 'ready', 'busy': False})
            raise httpx.ReadTimeout('PRIVATE_TOKEN_OR_URL')

        backend = LocalBackend('L' * 64, transport=httpx.MockTransport(handler))
        try:
            self.assertEqual(await backend.health(), ('ready', False))
            result = await backend.execute('/v1/intent', {}, 1)
            self.assertTrue(result.uncertain)
            self.assertEqual(result.status_code, 502)
            self.assertEqual(result.body, {'detail': 'backend_request_failed'})
        finally:
            await backend.close()


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.config = Configuration('wss://example.invalid/internal/vlm/worker', 'W' * 64, 'L' * 64,
                                    root / 'state.json', root / 'stop.json')
        self.running = []

    async def asyncTearDown(self):
        for worker, task, backend in self.running:
            worker.request_stop()
            backend.release.set()
            backend.idle.set()
        if self.running:
            await asyncio.wait_for(asyncio.gather(*(entry[1] for entry in self.running), return_exceptions=True), 2)
        self.temporary.cleanup()

    async def eventually(self, predicate, timeout=1):
        async with asyncio.timeout(timeout):
            while not predicate():
                await asyncio.sleep(.002)

    async def start_worker(self, *sockets, backend=None):
        backend = backend or FakeBackend()
        connector = FakeConnector(*sockets)
        worker = Worker(self.config, backend, connector=connector, heartbeat_s=.02, state_s=.01,
                        stop_poll_s=.005, reconnect_s=.02, reconnect_max_s=.05, drain_poll_s=.01)
        task = asyncio.create_task(worker.run())
        self.running.append((worker, task, backend))
        return worker, task, backend, connector

    async def ready(self, socket):
        await self.eventually(lambda: any(row['type'] == 'ready' for row in socket.sent))

    async def test_heartbeat_continues_during_blocked_job_and_no_private_state(self):
        socket = FakeSocket()
        worker, task, backend, connector = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job())
        await backend.started.wait()
        await self.eventually(lambda: sum(row['type'] == 'heartbeat' and row['backend_busy'] for row in socket.sent) >= 2)
        self.assertFalse(task.done())
        backend.release.set()
        await self.eventually(lambda: any(row['type'] == 'result' for row in socket.sent))
        result_index = next(index for index, row in enumerate(socket.sent) if row['type'] == 'result')
        self.assertEqual(socket.sent[result_index]['body']['now'], 'PRIVATE_ORIGINAL_OBSERVATION')
        self.assertEqual(socket.sent[result_index + 1]['type'], 'heartbeat')
        self.assertFalse(socket.sent[result_index + 1]['backend_busy'])
        worker.request_stop()
        await task
        state_text = self.config.state_path.read_text()
        for private in ('PRIVATE', 'example.invalid', 'W' * 64, 'L' * 64, 'job_id', 'frames', 'payload', 'body'):
            self.assertNotIn(private, state_text)
        state = json.loads(state_text)
        self.assertEqual(state['phase'], 'stopped')
        self.assertEqual(set(state), {'schema', 'instance_id', 'pid', 'phase', 'connected', 'backend_status', 'backend_busy', 'updated_at', 'active_job', 'error_code'})
        options = connector.calls[0][1]
        self.assertIsNone(options['proxy'])
        self.assertEqual(options['max_size'], MAX_REQUEST + 4096)
        self.assertEqual(options['additional_headers'], {'Authorization': 'Bearer ' + 'W' * 64})

    async def test_stop_file_drains_active_job_and_emits_unavailable(self):
        socket = FakeSocket()
        worker, task, backend, _ = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job())
        await backend.started.wait()
        self.config.stop_path.write_text(encode({'instance_id': worker.instance_id}))
        await self.eventually(worker.stop.is_set)
        await self.eventually(lambda: any(row['type'] == 'heartbeat' and row['backend_status'] == 'unavailable' for row in socket.sent))
        self.assertFalse(task.done())
        self.assertFalse(backend.cancelled)
        socket.feed(job())
        backend.release.set()
        await task
        self.assertEqual(len(backend.calls), 1)
        self.assertEqual(sum(row['type'] == 'result' for row in socket.sent), 1)

    async def test_disconnect_drains_then_reconnects_without_repeating_job(self):
        first, second = FakeSocket(), FakeSocket()
        worker, task, backend, connector = await self.start_worker(first, second)
        await self.ready(first)
        original = job()
        first.feed(original)
        await backend.started.wait()
        await first.close()
        await self.eventually(lambda: not worker.connected)
        await asyncio.sleep(.06)
        self.assertEqual(len(connector.calls), 1)
        self.assertFalse(backend.cancelled)
        backend.release.set()
        await self.ready(second)
        second.feed(original)
        await asyncio.sleep(.03)
        self.assertEqual(len(backend.calls), 1)
        second.feed(job())
        await self.eventually(lambda: len(backend.calls) == 2)
        worker.request_stop()
        await task

    async def test_worker_cancellation_waits_for_http(self):
        socket = FakeSocket()
        worker, task, backend, _ = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job())
        await backend.started.wait()
        task.cancel()
        await self.eventually(worker.stop.is_set)
        self.assertFalse(task.done())
        self.assertFalse(backend.cancelled)
        backend.release.set()
        await task

    async def test_explicit_job_task_cancel_does_not_cancel_http(self):
        socket = FakeSocket()
        worker, task, backend, _ = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job())
        await backend.started.wait()
        next(iter(worker.jobs)).cancel()
        await self.eventually(worker.stop.is_set)
        self.assertFalse(backend.cancelled)
        self.assertFalse(task.done())
        backend.release.set()
        await task
        self.assertFalse(backend.cancelled)

    async def test_uncertain_http_waits_for_known_idle_before_reconnect(self):
        first, second = FakeSocket(), FakeSocket()
        worker, task, backend, connector = await self.start_worker(first, second)
        await self.ready(first)
        backend.result = BackendResult(502, {'detail': 'backend_request_failed'}, True)
        first.feed(job())
        await backend.started.wait()
        backend.idle.clear()
        backend.release.set()
        await self.eventually(lambda: worker.uncertain)
        await first.close()
        await asyncio.sleep(.06)
        self.assertEqual(len(connector.calls), 1)
        self.assertTrue(worker.active_job)
        backend.idle.set()
        await self.ready(second)
        self.assertFalse(worker.uncertain)
        worker.request_stop()
        await task

    async def test_invalid_jobs_duplicate_ids_and_busy_rejection(self):
        socket = FakeSocket()
        worker, task, backend, _ = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job(path='https://bad.invalid'))
        await self.eventually(lambda: any(row['type'] == 'result' and row['status_code'] == 422 for row in socket.sent))
        self.assertFalse(backend.calls)
        original = job()
        socket.feed(original)
        await backend.started.wait()
        socket.feed(original)
        socket.feed(job())
        await self.eventually(lambda: any(row['type'] == 'result' and row['status_code'] == 429 for row in socket.sent))
        self.assertEqual(len(backend.calls), 1)
        backend.release.set()
        await self.eventually(lambda: any(row['type'] == 'result' and row['status_code'] == 200 for row in socket.sent))
        worker.request_stop()
        await task

    async def test_send_lock_keeps_busy_until_result_delivery(self):
        socket = FakeSocket()
        worker, task, backend, _ = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job())
        await backend.started.wait()
        await worker.send_lock.acquire()
        backend.release.set()
        await asyncio.sleep(.04)
        self.assertTrue(worker.active_job)
        self.assertTrue(worker.status_message('heartbeat')['backend_busy'])
        socket.feed(job())
        await asyncio.sleep(.02)
        self.assertEqual(len(backend.calls), 1)
        worker.send_lock.release()
        await self.eventually(lambda: any(row['type'] == 'result' and row['status_code'] == 200 for row in socket.sent))
        worker.request_stop()
        await task

    async def test_handshake_rejection_backoff_state_and_no_private_logs(self):
        invalid, final = FakeSocket(hello(protocol=2)), FakeSocket()
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            worker, task, _, connector = await self.start_worker(ConnectionError('PRIVATE_REMOTE'), invalid, final)
            await self.ready(final)
            self.assertFalse(any(row['type'] == 'ready' for row in invalid.sent))
            self.assertEqual(len(connector.calls), 3)
            self.assertGreater(json.loads(self.config.state_path.read_text())['updated_at'], 0)
            worker.request_stop()
            await task
        self.assertEqual(output.getvalue(), '')

    async def test_queued_heartbeat_cannot_overwrite_post_result_idle(self):
        result_entered, send_release = asyncio.Event(), asyncio.Event()

        class BlockResultSocket(FakeSocket):
            async def send(self, raw):
                if json.loads(raw)['type'] == 'result':
                    result_entered.set()
                    await send_release.wait()
                await super().send(raw)

        socket = BlockResultSocket()
        worker, task, backend, _ = await self.start_worker(socket)
        await self.ready(socket)
        socket.feed(job())
        await backend.started.wait()
        backend.release.set()
        await result_entered.wait()
        await asyncio.sleep(.05)  # A periodic heartbeat is queued behind result delivery.
        self.assertTrue(worker.active_job)
        send_release.set()
        await self.eventually(lambda: any(row['type'] == 'result' for row in socket.sent))
        await asyncio.sleep(.04)
        index = next(index for index, row in enumerate(socket.sent) if row['type'] == 'result')
        following = [row for row in socket.sent[index + 1:] if row['type'] == 'heartbeat']
        self.assertGreaterEqual(len(following), 2)
        self.assertTrue(all(row['backend_busy'] is False for row in following))
        worker.request_stop()
        await task

    async def test_stale_stop_instance_is_ignored(self):
        socket = FakeSocket()
        self.config.stop_path.write_text(encode({'instance_id': str(uuid4())}))
        worker, task, _, _ = await self.start_worker(socket)
        await self.ready(socket)
        await asyncio.sleep(.02)
        self.assertFalse(worker.stop.is_set())
        worker.request_stop()
        await task


if __name__ == '__main__':
    unittest.main()
