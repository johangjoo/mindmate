import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';
import { taskProcessingStatus } from '../api/task-processing';

const result = { created: 1, updated: 2, cancelled: 0, completed: 1, duplicates: 1, stale: 0 };
const finished = { pending_count: 0, last_processed_at: '2026-12-01T09:20:30.123456+09:00',
  last_session_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', last_result: result };
const empty = { pending_count: 0, last_processed_at: null, last_session_id: null, last_result: null };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });

test('schedule status preserves actual pending count and sanitizes private fields', () => {
  assert.deepEqual(taskProcessingStatus({ ...finished, pending_count: 7, secret: 'private', session: { status: 'done' },
    last_result: { ...result, source_quote: 'private' } }), {
    pending_count: 7, last_processed_at: finished.last_processed_at, last_result: result,
  });
  assert.deepEqual(taskProcessingStatus(empty), { pending_count: 0, last_processed_at: null, last_result: null });
  assert.equal(taskProcessingStatus({ ...empty, pending_count: 3 })?.pending_count, 3);
});

test('schedule status accepts the server-generated compact UUID without exposing it', () => {
  assert.deepEqual(taskProcessingStatus({ ...finished, last_session_id: 'aaaaaaaaaaaa4aaa8aaaaaaaaaaaaaaa' }), {
    pending_count: 0, last_processed_at: finished.last_processed_at, last_result: result,
  });
});

test('schedule status rejects partial history and malformed counts instead of inventing success', () => {
  for (const value of [null, [], {}, { ...empty, pending_count: -1 }, { ...empty, pending_count: 1.5 },
    { ...empty, pending_count: true }, { ...empty, pending_count: Number.MAX_SAFE_INTEGER + 1 },
    { ...finished, last_processed_at: null }, { ...finished, last_processed_at: '2026-12-01' },
    { ...finished, last_session_id: 'wrong' }, { ...finished, last_result: null },
    { ...finished, last_result: { ...result, created: '1' } },
    { ...finished, last_result: { ...result, stale: -1 } },
    { ...finished, last_result: { created: 0 } }]) assert.equal(taskProcessingStatus(value), null);
});

type Calls = { path: string; method: string; key: string | null }[];
async function harness(run: (h: { call: (path: string, method?: string, authenticated?: boolean) => Promise<Response>; calls: Calls }) => Promise<void>,
  options: { data?: unknown; available?: boolean; fail?: boolean } = {}) {
  const calls: Calls = [];
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    calls.push({ path: url.pathname + url.search, method: init?.method ?? 'GET', key: new Headers(init?.headers).get('X-API-Key') });
    if (url.pathname === '/openapi.json') return json({ paths: options.available === false ? {} : {
      '/users/{user_id}/task-processing/status': { get: {} },
    } });
    if (url.pathname === '/users/a') return json({ user_id: 'a', user_name: 'Fixture' });
    if (url.pathname === '/users/a/task-processing/status')
      return options.fail ? json({ detail: 'PRIVATE ERROR' }, 500) : json(options.data ?? finished);
    throw new Error('Unexpected upstream request: ' + url.pathname);
  };
  const server = createApi({ baseUrl: 'http://upstream.invalid', fetch: transport, secret: 'a'.repeat(64),
    secureCookie: false, prototypeAccount: null }).listen(0, '127.0.0.1');
  await new Promise<void>(resolve => server.once('listening', resolve));
  const base = 'http://127.0.0.1:' + (server.address() as AddressInfo).port + '/api/v1/';
  try {
    const login = await fetch(base + 'auth/login', { method: 'POST',
      headers: { 'X-Mindmate-Request': '1', 'Content-Type': 'application/json' },
      body: JSON.stringify({ userId: 'a', apiKey: 'mk_test_a' }) });
    assert.equal(login.status, 200);
    const cookie = login.headers.get('set-cookie')!.split(';')[0];
    await run({ calls, call: (path, method = 'GET', authenticated = true) => fetch(base + path, {
      method, headers: { 'X-Mindmate-Request': '1', ...(authenticated ? { Cookie: cookie } : {}) },
    }) });
  } finally { await new Promise<void>((resolve, reject) => server.close(e => e ? reject(e) : resolve())); }
}

test('global schedule progress uses cookie identity and exposes only a read route', async () => harness(async ({ call, calls }) => {
  assert.equal((await call('task-processing', 'GET', false)).status, 401);
  assert.equal((await (await call('capabilities')).json()).data.taskProcessing, true);
  const response = await call('task-processing?userId=b&session_id=ignored');
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('cache-control'), 'no-store');
  assert.deepEqual((await response.json()).data, { pending_count: 0, last_processed_at: finished.last_processed_at, last_result: result });
  assert.deepEqual(calls.at(-1), { path: '/users/a/task-processing/status', method: 'GET', key: 'mk_test_a' });
  const before = calls.length;
  for (const method of ['POST', 'PUT', 'PATCH', 'DELETE']) assert.equal((await call('task-processing', method)).status, 404);
  assert.equal(calls.length, before);
  assert.ok(calls.every(call => call.method === 'GET' && !call.path.includes('flush')));
}));

test('missing schedule capability cannot trigger an upstream status call', async () => harness(async ({ call, calls }) => {
  assert.equal((await (await call('capabilities')).json()).data.taskProcessing, false);
  assert.equal((await call('task-processing')).status, 501);
  assert.ok(!calls.some(call => call.path.endsWith('/task-processing/status')));
}, { available: false }));

test('invalid schedule status is rejected rather than shown as empty', async () => harness(async ({ call }) => {
  const response = await call('task-processing');
  assert.equal(response.status, 502);
  assert.equal((await response.json()).code, 'INVALID_RESPONSE');
}, { data: { ...finished, pending_count: '0' } }));

test('schedule status upstream failure does not leak its body or claim success', async () => harness(async ({ call }) => {
  const response = await call('task-processing');
  assert.equal(response.status, 502);
  const body = await response.text();
  assert.ok(!body.includes('PRIVATE'));
  assert.equal(JSON.parse(body).success, false);
}, { fail: true }));
