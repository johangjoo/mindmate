"""Offline broker/API tests: fake inference only, no services, DB, or GPU."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from proactive.intent_protocol import MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES
from server.inference_api import create_router
from server.vlm_worker import (MAX_WORKER_MESSAGE, Session, WorkerBroker,
                               WorkerUnavailable, authorized, configured_mode,
                               create_worker_router)


def health_message(kind='ready', **changes):
    return dict(type=kind, protocol=1, backend_status='ready', backend_busy=False, **changes)


def observation(variant='v2_legacy', request_id='fake-observation'):
    offsets = (110,) if variant == 'v1' else (100, 105, 110)
    return dict(request_id=request_id, variant=variant,
                frames=[dict(timestamp=t, jpeg='fake-encoded-jpeg') for t in offsets])


def result_message(job, body=None, status=200):
    return dict(type='result', job_id=job['job_id'], status_code=status,
                body={} if body is None else body)


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.queue = asyncio.Queue()
        self.closed = []
        self.error = None

    async def send_json(self, message):
        self.sent.append(message)
        await self.queue.put(message)
        if self.error:
            raise self.error

    async def close(self, code):
        self.closed.append(code)


class BrokerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.socket = FakeSocket()
        self.broker = WorkerBroker(request_timeout=.08, heartbeat_timeout=2)
        self.session = Session(self.socket)
        self.broker.session = self.session
        self.broker.consume(self.session, health_message())

    async def start_job(self, payload=None):
        task = asyncio.create_task(self.broker.infer('/v1/benchmark', payload or observation()))
        job = await asyncio.wait_for(self.socket.queue.get(), 1)
        return task, job

    async def test_reservation_prevents_concurrent_jobs_and_preserves_payload(self):
        payload = observation()
        task, job = await self.start_job(payload)
        self.assertTrue(self.broker.health()['busy'])
        self.assertEqual(job['path'], '/v1/benchmark')
        self.assertEqual(job['payload'], payload)
        with self.assertRaises(WorkerUnavailable):
            await self.broker.infer('/v1/intent', payload)
        self.assertEqual(len(self.socket.sent), 1)
        body = {'request_prompt_sha256': None, 'issues': [], 'valid': False, 'allowed': None}
        self.broker.consume(self.session, result_message(job, body))
        status, actual, elapsed = await task
        self.assertEqual((status, actual), (200, body))
        self.assertGreaterEqual(elapsed, 0)
        self.assertFalse(self.broker.health()['busy'])

    async def test_timeout_keeps_reservation_until_late_matching_result(self):
        task, job = await self.start_job()
        with self.assertRaisesRegex(WorkerUnavailable, 'timed out'):
            await task
        pending = self.session.pending
        self.assertIsNotNone(pending)
        self.assertFalse(pending.future.cancelled())
        with self.assertRaises(WorkerUnavailable):
            await self.broker.infer('/v1/benchmark', observation())
        self.broker.consume(self.session, result_message(job))
        self.assertIsNone(self.session.pending)
        next_task, next_job = await self.start_job()
        self.assertNotEqual(next_job['job_id'], job['job_id'])
        self.broker.consume(self.session, result_message(next_job))
        await next_task

    async def test_caller_cancellation_does_not_cancel_gpu_reservation(self):
        task, job = await self.start_job()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.broker.health()['busy'])
        self.assertFalse(self.session.pending.future.cancelled())
        self.broker.consume(self.session, result_message(job))
        self.assertFalse(self.broker.health()['busy'])
        self.assertEqual(self.broker.completed_jobs, 1)

    async def test_disconnect_fails_pending_without_replaying_to_new_session(self):
        task, old_job = await self.start_job()
        self.broker.detach(self.session)
        with self.assertRaises(WorkerUnavailable):
            await task
        self.assertFalse(self.broker.health()['connected'])
        replacement = Session(FakeSocket())
        self.broker.session = replacement
        self.broker.consume(replacement, health_message())
        self.assertIsNone(replacement.pending)
        self.assertFalse(replacement.socket.sent)
        self.broker.detach(self.session)
        self.assertIs(self.broker.session, replacement)

    async def test_failed_or_partial_send_detaches_and_does_not_retry(self):
        self.socket.error = OSError('simulated send failure')
        with self.assertRaises(WorkerUnavailable):
            await self.broker.infer('/v1/benchmark', observation())
        self.assertIsNone(self.broker.session)
        self.assertEqual(self.socket.closed, [1011])
        self.assertEqual(len(self.socket.sent), 1)

    async def test_stale_or_not_ready_or_backend_busy_does_not_dispatch(self):
        self.session.last_seen = time.monotonic()-3
        self.assertFalse(self.broker.health()['connected'])
        with self.assertRaises(WorkerUnavailable):
            await self.broker.infer('/v1/benchmark', observation())
        for status, busy in (('not_loaded', False), ('unavailable', False), ('ready', True)):
            self.broker.consume(self.session, dict(type='heartbeat', protocol=1,
                backend_status=status, backend_busy=busy))
            with self.assertRaises(WorkerUnavailable):
                await self.broker.infer('/v1/benchmark', observation())
        self.assertFalse(self.socket.sent)

    async def test_invalid_path_and_oversize_request_do_not_reserve(self):
        for path, payload in (('/v1/tts', {}), ('/v1/intent', []),
                              ('/v1/benchmark', {'data':'x'*MAX_REQUEST_BYTES})):
            with self.assertRaises(ValueError):
                await self.broker.infer(path, payload)
        self.assertIsNone(self.session.pending)
        self.assertFalse(self.socket.sent)

    async def test_response_status_size_finiteness_and_matching_id_are_required(self):
        task, job = await self.start_job()
        invalid = [dict(result_message(job), job_id='wrong'),
                   result_message(job, status=True), result_message(job, status=302),
                   result_message(job, body=[]), result_message(job, body={'x':float('nan')}),
                   result_message(job, body={'x':'x'*MAX_RESPONSE_BYTES})]
        for message in invalid:
            with self.subTest(message_type=str(message.get('status_code'))):
                with self.assertRaises(ValueError):
                    self.broker.consume(self.session, message)
                self.assertIsNotNone(self.session.pending)
        self.broker.consume(self.session, result_message(job, status=422, body={'detail':'invalid'}))
        self.assertEqual((await task)[:2], (422, {'detail':'invalid'}))

    async def test_health_requires_ready_greeting_and_strict_protocol(self):
        fresh = Session(FakeSocket())
        for message in (health_message('heartbeat'), [], {'type':'unknown'},
                        dict(health_message(), protocol=True),
                        dict(health_message(), backend_busy='false'),
                        dict(health_message(), backend_status='anything')):
            with self.assertRaises(ValueError):
                self.broker.consume(fresh, message)
        self.assertFalse(fresh.greeted)


class WorkerAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.token = 'worker-test-secret-'*3
        self.token_file = Path(self.temp.name)/'worker-token.txt'
        self.token_file.write_text(self.token, encoding='utf-8')
        self.env = patch.dict(os.environ, {
            'MINDMATE_VLM_MODE':'worker', 'MINDMATE_INFERENCE_USERS':'alice',
            'MINDMATE_VLM_WORKER_TOKEN_FILE':str(self.token_file),
            'MINDMATE_INTERNAL_VLM_TOKEN_FILE':str(Path(self.temp.name)/'not-created'),
        })
        self.env.start()
        self.broker = WorkerBroker(request_timeout=.4, heartbeat_timeout=2)
        self.transport_calls = []
        def backend(request):
            self.transport_calls.append(request)
            return httpx.Response(200, json={'status':'ready', 'loaded_model':'qwen-1.7b'})
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != 'key-'+user_id:
                raise HTTPException(401)
        self.app = FastAPI()
        self.app.include_router(create_worker_router(self.broker))
        self.app.include_router(create_router(auth, transport=httpx.MockTransport(backend), worker=self.broker))
        self.client = TestClient(self.app).__enter__()
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.worker_headers = {'Authorization':'Bearer '+self.token}
        self.user_headers = {'X-API-Key':'key-alice'}
        self.base = '/users/alice/inference/vlm'

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.pool.shutdown(wait=True)
        self.env.stop()
        self.temp.cleanup()

    def connect(self):
        return self.client.websocket_connect('/internal/vlm/worker', headers=self.worker_headers)

    def greet(self, ws, status='ready', busy=False):
        hello = ws.receive_json()
        self.assertEqual(hello['type'], 'hello')
        self.assertEqual(hello['protocol'], 1)
        self.assertNotIn(self.token, json.dumps(hello))
        ws.send_json(dict(type='ready', protocol=1, backend_status=status, backend_busy=busy))
        # HTTP shares the ASGI loop and observes the ready message before returning.
        state = self.client.get(self.base+'/health', headers=self.user_headers)
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state.json()['status'], status)

    def post(self, kind='benchmark', data=None, headers=None):
        return self.client.post(self.base+'/v1/'+kind, json=observation() if data is None else data,
                                headers=self.user_headers if headers is None else headers)

    def pending_request(self, ws, kind='benchmark', data=None):
        future = self.pool.submit(self.post, kind, data)
        job = ws.receive_json()
        self.assertEqual(job['type'], 'job')
        return future, job

    def test_authentication_mode_and_token_file_fail_closed(self):
        for header in ({}, {'Authorization':'Bearer wrong'}):
            with self.assertRaises(WebSocketDisconnect) as caught:
                with self.client.websocket_connect('/internal/vlm/worker', headers=header):
                    self.fail('Unauthenticated connection accepted')
            self.assertEqual(caught.exception.code, 1008)
        for mode in ('local', 'bad-setting'):
            with patch.dict(os.environ, MINDMATE_VLM_MODE=mode):
                with self.assertRaises(WebSocketDisconnect):
                    with self.connect():
                        self.fail('Disabled worker accepted')
        for content in ('short', None):
            if content is None:
                self.token_file.unlink()
            else:
                self.token_file.write_text(content)
            self.assertFalse(authorized(self.worker_headers['Authorization']))

    def test_non_ascii_authorization_is_rejected_without_exception(self):
        self.assertFalse(authorized('Bearer non-ascii-\u00e9'))

    def test_worker_health_is_authenticated_and_public_health_offline_is_503(self):
        self.assertEqual(self.client.get('/internal/vlm/worker/health').status_code, 401)
        state = self.client.get('/internal/vlm/worker/health', headers=self.worker_headers)
        self.assertEqual(state.status_code, 200)
        self.assertFalse(state.json()['connected'])
        self.assertEqual(self.client.get(self.base+'/health', headers=self.user_headers).status_code, 503)
        self.assertFalse(self.transport_calls)

    def test_one_worker_and_ready_health_without_private_metadata(self):
        with self.connect() as ws:
            self.greet(ws)
            state = self.client.get(self.base+'/health', headers=self.user_headers).json()
            self.assertEqual(state, dict(status='ready', busy=False, backend='notebook', connected=True))
            with self.assertRaises(WebSocketDisconnect) as caught:
                with self.connect():
                    self.fail('Second worker accepted')
            self.assertEqual(caught.exception.code, 1008)
            self.assertTrue(self.broker.health()['connected'])

    def test_public_auth_and_invalid_input_do_not_dispatch(self):
        with self.connect() as ws:
            self.greet(ws)
            self.assertEqual(self.post(headers={}).status_code, 401)
            other='/users/bob/inference/vlm/v1/benchmark'
            self.assertEqual(self.client.post(other, headers={'X-API-Key':'key-bob'}, json=observation()).status_code, 403)
            for value in (dict(observation(), variant='invalid'), dict(observation(), url='http://other'),
                          dict(observation(), frames=[])):
                self.assertEqual(self.post(data=value).status_code, 422)
            self.assertIsNone(self.broker.session.pending)
            self.assertEqual(self.broker.completed_jobs, 0)
            self.assertFalse(self.transport_calls)

    def test_benchmark_and_intent_preserve_body_without_forwarding_credentials(self):
        with self.connect() as ws:
            self.greet(ws)
            for kind in ('benchmark', 'intent'):
                payload = observation()
                if kind == 'intent':
                    payload.pop('variant')
                future, job = self.pending_request(ws, kind, payload)
                self.assertEqual(job['path'], '/v1/'+kind)
                self.assertEqual(job['payload'], payload)
                encoded=json.dumps(job)
                for secret in (self.token, 'key-alice', 'X-API-Key', 'Authorization'):
                    self.assertNotIn(secret, encoded)
                body=dict(request_id=payload['request_id'], valid=False, allowed=None,
                          request_prompt_sha256=None, issues=['length_contract'], arbitrary_metadata={'kept':True})
                ws.send_json(result_message(job, body))
                result=future.result(timeout=2)
                self.assertEqual(result.status_code, 200)
                for key, value in body.items():
                    self.assertEqual(result.json()[key], value)
                if kind == 'benchmark':
                    self.assertEqual(result.json()['execution_backend'], 'notebook')
                    self.assertGreaterEqual(result.json()['relay_s'], 0)
                else:
                    self.assertNotIn('relay_s', result.json())
            self.assertFalse(self.transport_calls)

    def test_concurrent_routes_are_rejected_while_existing_job_completes(self):
        with self.connect() as ws:
            self.greet(ws)
            future, job = self.pending_request(ws)
            payload=observation(); payload.pop('variant')
            self.assertEqual(self.post('intent', payload).status_code, 503)
            self.assertTrue(self.client.get(self.base+'/health', headers=self.user_headers).json()['busy'])
            ws.send_json(result_message(job))
            self.assertEqual(future.result(timeout=2).status_code, 200)

    def test_v3_score_candidate_survives_public_worker_relay_without_thresholding(self):
        # The app applies the chosen .55/.70/.85 threshold. The relay must not
        # silently impose medium, or turn the model's diagnostic WAIT into denial.
        for variant in ('v3', 'v3_5'):
            with self.connect() as ws:
                self.greet(ws)
                payload = observation(variant=variant)
                future, job = self.pending_request(ws, data=payload)
                self.assertEqual(job['payload'], payload)
                body = dict(variant=variant, request_id=payload['request_id'], valid=True,
                            allowed=True, prediction=dict(score=.55, attention='CASUAL', decision='WAIT'),
                            config=dict(verdict_basis='score_candidate_requires_threshold'), issues=[])
                ws.send_json(result_message(job, body))
                result = future.result(timeout=2)
                self.assertEqual(result.status_code, 200)
                for key, value in body.items():
                    self.assertEqual(result.json()[key], value)
                self.assertEqual(result.json()['execution_backend'], 'notebook')
                self.assertFalse(self.transport_calls)

    def test_timeout_releases_http_lock_but_retains_worker_reservation(self):
        with self.connect() as ws:
            self.greet(ws)
            future, job = self.pending_request(ws)
            self.assertEqual(future.result(timeout=2).status_code, 503)
            self.assertTrue(self.broker.health()['busy'])
            self.assertEqual(self.post().status_code, 503)
            ws.send_json(result_message(job))
            self.assertFalse(self.client.get(self.base+'/health', headers=self.user_headers).json()['busy'])
            followup, new_job=self.pending_request(ws)
            self.assertNotEqual(new_job['job_id'], job['job_id'])
            ws.send_json(result_message(new_job))
            self.assertEqual(followup.result(timeout=2).status_code, 200)

    def test_http_caller_cancellation_retains_worker_until_result_drain(self):
        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test') as client:
                return await client.post(self.base+'/v1/benchmark', headers=self.user_headers, json=observation())
        with self.connect() as ws:
            self.greet(ws)
            task=self.client.portal.start_task_soon(request)
            job=ws.receive_json()
            task.cancel()
            self.assertTrue(self.client.get(self.base+'/health', headers=self.user_headers).json()['busy'])
            self.assertEqual(self.post().status_code, 503)
            ws.send_json(result_message(job))
            self.assertFalse(self.client.get(self.base+'/health', headers=self.user_headers).json()['busy'])

    def test_disconnect_503_and_reconnect_has_no_old_job(self):
        with self.connect() as ws:
            self.greet(ws)
            future, old_job=self.pending_request(ws)
        self.assertEqual(future.result(timeout=2).status_code, 503)
        self.assertEqual(self.client.get(self.base+'/health', headers=self.user_headers).status_code, 503)
        with self.connect() as ws:
            self.greet(ws)
            self.assertIsNone(self.broker.session.pending)
            future, new_job=self.pending_request(ws, data=observation(request_id='new'))
            self.assertNotEqual(old_job['job_id'], new_job['job_id'])
            self.assertEqual(new_job['payload']['request_id'], 'new')
            ws.send_json(result_message(new_job))
            self.assertEqual(future.result(timeout=2).status_code, 200)

    def test_malformed_duplicate_nonfinite_and_oversize_messages_disconnect(self):
        samples=['not json', '[]', '{"type":"ready","type":"heartbeat"}',
                 '{"type":"heartbeat","protocol":NaN}', 'x'*(MAX_WORKER_MESSAGE+1)]
        for raw in samples:
            with self.subTest(raw=raw[:30]), self.connect() as ws:
                self.greet(ws)
                ws.send_text(raw)
                with self.assertRaises(WebSocketDisconnect) as caught:
                    ws.receive_json()
                self.assertEqual(caught.exception.code, 1011)
            self.assertFalse(self.broker.health()['connected'])

    def test_binary_message_is_closed_as_invalid_protocol(self):
        with self.connect() as ws:
            self.greet(ws)
            ws.send_bytes(b'not a text protocol message')
            with self.assertRaises(WebSocketDisconnect) as caught:
                ws.receive_json()
            self.assertEqual(caught.exception.code, 1011)

    def test_wrong_result_id_disconnects_and_rejects_pending_request(self):
        with self.connect() as ws:
            self.greet(ws)
            future, job=self.pending_request(ws)
            ws.send_json(dict(result_message(job), job_id='different-job'))
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
            self.assertEqual(future.result(timeout=2).status_code, 503)

    def test_heartbeat_timeout_closes_connection_and_marks_offline(self):
        self.broker.heartbeat_timeout=.08
        with self.connect() as ws:
            self.greet(ws)
            with self.assertRaises(WebSocketDisconnect) as caught:
                ws.receive_json()
            self.assertEqual(caught.exception.code, 1011)
        self.assertFalse(self.broker.health()['connected'])

    def test_worker_errors_are_sanitized_and_tts_stays_local(self):
        with self.connect() as ws:
            self.greet(ws)
            for code, expected in ((422,422),(503,503),(502,502)):
                future, job=self.pending_request(ws)
                ws.send_json(result_message(job, {'detail':'private-traceback'}, status=code))
                response=future.result(timeout=2)
                self.assertEqual(response.status_code, expected)
                self.assertNotIn('private-traceback', response.text)
            self.assertEqual(self.client.get('/users/alice/inference/tts/health', headers=self.user_headers).status_code, 200)
            self.assertEqual(len(self.transport_calls), 1)
            self.assertEqual(self.transport_calls[0].url.path, '/health')


if __name__ == '__main__':
    unittest.main()
