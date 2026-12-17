import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createECDH } from 'node:crypto';
import { request as httpRequest } from 'node:http';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';

const curve = createECDH('prime256v1');
curve.setPrivateKey(Buffer.from('01'.padStart(64, '0'), 'hex'));
const publicKey = curve.getPublicKey().toString('base64url');
const keys = { p256dh: publicKey, auth: Buffer.alloc(16, 1).toString('base64url') };
const endpoint = 'https://push.example.invalid/send/fixture-1?token=opaque';
const config = { enabled: true, public_key: publicKey };
const schema = { paths: {
  '/users/{user_id}/push-config': { get: {} },
  '/users/{user_id}/push-subscriptions': { post: {}, delete: {} },
  '/users/{user_id}/push-subscription-status': { post: {} },
} };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { 'Content-Type': 'application/json' },
});
type Call = { path: string; method: string; key: string | null; body: unknown; redirect?: RequestRedirect };
type Options = { schema?: unknown; config?: unknown; result?: unknown; failure?: number; invalidJson?: boolean };
type Invoke = { method?: string; body?: unknown; account?: 'a' | 'b' | null; headers?: Record<string, string>; guard?: boolean };

// The OS may allocate a browser-blocked ephemeral port. This local test client
// deliberately uses HTTP directly; every upstream request still uses the mock.
function localFetch(url: string, init: RequestInit = {}): Promise<Response> {
  return new Promise((resolve, reject) => {
    const headers = new Headers(init.headers);
    if (typeof init.body === 'string') headers.set('Content-Length', String(Buffer.byteLength(init.body)));
    const request = httpRequest(url, { method: init.method, headers: Object.fromEntries(headers), agent: false }, response => {
      const chunks: Buffer[] = [];
      response.on('data', chunk => chunks.push(Buffer.from(chunk)));
      response.on('error', reject);
      response.on('end', () => {
        const headers = new Headers();
        for (const [name, value] of Object.entries(response.headers)) {
          if (value !== undefined) for (const item of Array.isArray(value) ? value : [value]) headers.append(name, item);
        }
        resolve(new Response(Buffer.concat(chunks), { status: response.statusCode, headers }));
      });
    });
    request.on('error', reject);
    request.end(init.body);
  });
}

async function harness(run: (h: { call: (path: string, options?: Invoke) => Promise<Response>; calls: Call[] }) => Promise<void>, options: Options = {}) {
  const calls: Call[] = [];
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    const method = init?.method ?? 'GET';
    calls.push({ path: url.pathname + url.search, method, key: new Headers(init?.headers).get('X-API-Key'),
      body: init?.body === undefined ? undefined : JSON.parse(String(init.body)), redirect: init?.redirect });
    if (url.pathname === '/openapi.json') return json(options.schema ?? schema);
    const match = /^\/users\/(a|b)(\/.*)?$/.exec(url.pathname);
    if (!match) throw new Error('Unexpected upstream request');
    if (!match[2]) return json({ user_id: match[1], user_name: 'Fixture ' + match[1] });
    if (options.failure) return json({ detail: 'PRIVATE upstream detail' }, options.failure);
    if (options.invalidJson) return new Response('PRIVATE not JSON', { status: 200 });
    if (match[2] === '/push-config') return json(options.config === undefined ? config : options.config);
    if (match[2] === '/push-subscription-status' || match[2] === '/push-subscriptions') {
      return json(options.result === undefined ? { subscribed: method !== 'DELETE' } : options.result);
    }
    throw new Error('Unexpected upstream route');
  };
  const server = createApi({ baseUrl: 'http://upstream.invalid', fetch: transport, secret: 't113-fixture-'.repeat(6),
    secureCookie: false, prototypeAccount: null }).listen(0, '127.0.0.1');
  await new Promise<void>(resolve => server.once('listening', resolve));
  const base = 'http://127.0.0.1:' + (server.address() as AddressInfo).port + '/api/v1/';
  const cookies = { a: '', b: '' };
  try {
    for (const userId of ['a', 'b'] as const) {
      const response = await localFetch(base + 'auth/login', { method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Mindmate-Request': '1' },
        body: JSON.stringify({ userId, apiKey: 'mk_fixture_' + userId }),
      });
      assert.equal(response.status, 200);
      cookies[userId] = response.headers.get('set-cookie')!.split(';')[0];
    }
    await run({ calls, call: (path, request = {}) => localFetch(base + path, {
      method: request.method ?? 'GET', headers: {
        ...(request.guard === false ? {} : { 'X-Mindmate-Request': '1' }),
        ...(request.account === null ? {} : { Cookie: cookies[request.account ?? 'a'] }),
        ...(request.body === undefined ? {} : { 'Content-Type': 'application/json' }), ...request.headers,
      }, ...(request.body === undefined ? {} : { body: JSON.stringify(request.body) }),
    }) });
  } finally { await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve())); }
}
const pushCalls = (calls: Call[]) => calls.filter(call => /\/push-(?:config|subscriptions|subscription-status)$/.test(call.path));

test('push capability/config GET never creates subscriptions and strips upstream metadata', async () => harness(async ({ call, calls }) => {
  assert.equal((await (await call('capabilities')).json()).data.webPush, true);
  const response = await call('push/config?userId=b&endpoint=https://other.invalid');
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('cache-control'), 'no-store');
  assert.deepEqual((await response.json()).data, config);
  assert.deepEqual(pushCalls(calls), [{ path: '/users/a/push-config', method: 'GET', key: 'mk_fixture_a', body: undefined, redirect: 'error' }]);
  assert.equal((await call('push/status')).status, 404);
  assert.equal((await call('push/subscriptions')).status, 404);
  assert.ok(pushCalls(calls).every(row => row.method === 'GET'));
}, { config: { ...config, api_key: 'PRIVATE', account: 'PRIVATE', endpoint: 'PRIVATE' } }));

test('push endpoints require cookie auth and same-origin write guard', async () => harness(async ({ call, calls }) => {
  const before = calls.length;
  for (const [path, method] of [['push/config', 'GET'], ['push/status', 'POST'], ['push/subscriptions', 'POST'], ['push/subscriptions', 'DELETE']]) {
    assert.equal((await call(path, { method, account: null, ...(method === 'GET' ? {} : { body: { endpoint, keys } }) })).status, 401);
  }
  const guards: Invoke[] = [{ guard: false }, { headers: { Origin: 'https://other.invalid' } }, { headers: { 'Sec-Fetch-Site': 'cross-site' } }];
  for (const options of guards) {
    assert.equal((await call('push/subscriptions', { method: 'POST', body: { endpoint, keys }, ...options })).status, 403);
  }
  assert.equal(calls.length, before);
}));

test('subscription create uses the signed cookie account and strips request-body pollution', async () => harness(async ({ call, calls }) => {
  for (const account of ['a', 'b'] as const) {
    const response = await call('push/subscriptions?userId=other', { account, method: 'POST', body: {
      endpoint, keys: { ...keys, private_key: 'PRIVATE' }, userId: 'other', user_id: 'other', apiKey: 'wrong',
      subscribed: false, baseUrl: 'https://other.invalid', url: 'https://other.invalid', task_id: 3,
    } });
    assert.equal(response.status, 200);
    assert.deepEqual((await response.json()).data, { subscribed: true });
    assert.deepEqual(calls.at(-1), { path: '/users/' + account + '/push-subscriptions', method: 'POST', key: 'mk_fixture_' + account,
      body: { endpoint, keys }, redirect: 'error' });
  }
}, { result: { subscribed: true, user_id: 'PRIVATE', subscription_id: 'PRIVATE', api_key: 'PRIVATE' } }));

test('status and unsubscribe stay available when sending is disabled, with cookie scope only', async () => harness(async ({ call, calls }) => {
  assert.deepEqual((await (await call('push/config')).json()).data, { enabled: false, public_key: null });
  for (const [path, method] of [['push/status', 'POST'], ['push/subscriptions', 'DELETE']]) {
    const response = await call(path + '?userId=b', { method, body: { endpoint, userId: 'b', keys, apiKey: 'wrong' } });
    assert.equal(response.status, 200);
    assert.equal((await response.json()).data.subscribed, method !== 'DELETE');
    assert.deepEqual(calls.at(-1), { path: '/users/a/' + (method === 'DELETE' ? 'push-subscriptions' : 'push-subscription-status'),
      method, key: 'mk_fixture_a', body: { endpoint }, redirect: 'error' });
  }
  assert.equal(pushCalls(calls).filter(row => row.path.endsWith('/push-subscriptions') && row.method === 'POST').length, 0);
}, { config: { enabled: false, public_key: null } }));

test('missing any required push API disables capability and blocks all upstream push requests', async () => {
  for (const partialSchema of [{ paths: {} }, { paths: {
    ...schema.paths, '/users/{user_id}/push-subscriptions': { post: {} },
  } }]) await harness(async ({ call, calls }) => {
    assert.equal((await (await call('capabilities')).json()).data.webPush, false);
    for (const [path, method] of [['push/config', 'GET'], ['push/status', 'POST'], ['push/subscriptions', 'POST'], ['push/subscriptions', 'DELETE']]) {
      assert.equal((await call(path, { method, ...(method === 'GET' ? {} : { body: { endpoint, keys } }) })).status, 501);
    }
    assert.equal(pushCalls(calls).length, 0);
  }, { schema: partialSchema });
});

test('push endpoints reject non-HTTPS, credentials, fragments, missing or oversized URL values', async () => harness(async ({ call, calls }) => {
  const invalid = [undefined, null, 1, '', '/send/relative', 'http://push.example/send', 'data:text/plain,wrong',
    'https://name:secret@push.example/send', 'https://push.example/send#fragment', 'https://push.example/' + 'a'.repeat(2048)];
  for (const bad of invalid) {
    for (const [path, method] of [['push/status', 'POST'], ['push/subscriptions', 'POST'], ['push/subscriptions', 'DELETE']]) {
      assert.equal((await call(path, { method, body: { endpoint: bad, keys } })).status, 400);
    }
  }
  assert.equal(pushCalls(calls).length, 0);
}));

test('push subscriptions reject malformed base64url P-256 and auth keys before forwarding', async () => harness(async ({ call, calls }) => {
  const compressed = Buffer.alloc(65, 1); compressed[0] = 3;
  const invalid = [undefined, null, {}, [], { ...keys, p256dh: 'a'.repeat(86) }, { ...keys, p256dh: publicKey + '=' },
    { ...keys, p256dh: '+' + publicKey.slice(1) }, { ...keys, p256dh: compressed.toString('base64url') },
    { ...keys, auth: 'a'.repeat(21) }, { ...keys, auth: keys.auth + '=' }, { ...keys, auth: '/' + keys.auth.slice(1) },
    { ...keys, auth: 1 }, { ...keys, p256dh: 1 }];
  for (const bad of invalid) {
    const response = await call('push/subscriptions', { method: 'POST', body: { endpoint, keys: bad } });
    assert.equal(response.status, 400);
  }
  assert.equal(pushCalls(calls).length, 0);
}));

test('malformed config is rejected including non-null invalid keys while disabled', async () => {
  const invalid = [null, {}, [], { enabled: 1, public_key: publicKey }, { enabled: true, public_key: null },
    { enabled: true, public_key: 'invalid' }, { enabled: true, public_key: 'A'.repeat(87) },
    { enabled: false, public_key: undefined }, { enabled: false, public_key: 1 }, { enabled: false, public_key: 'invalid' }];
  for (const value of invalid) await harness(async ({ call }) => {
    const response = await call('push/config');
    assert.equal(response.status, 502, JSON.stringify(value));
    assert.equal((await response.json()).code, 'INVALID_RESPONSE');
  }, { config: value });
});

test('bad subscription responses never claim a successful registration or removal', async () => {
  for (const result of [null, {}, [], { subscribed: 'true' }, { subscribed: 1 }]) await harness(async ({ call }) => {
    for (const [path, method] of [['push/status', 'POST'], ['push/subscriptions', 'POST'], ['push/subscriptions', 'DELETE']]) {
      const response = await call(path, { method, body: { endpoint, keys } });
      assert.equal(response.status, 502); assert.equal((await response.json()).code, 'INVALID_RESPONSE');
    }
  }, { result });
  for (const [method, subscribed] of [['POST', false], ['DELETE', true]] as const) await harness(async ({ call }) => {
    assert.equal((await call('push/subscriptions', { method, body: { endpoint, keys } })).status, 502);
  }, { result: { subscribed } });
});

test('status accepts a genuinely missing subscription without manufacturing registration', async () => harness(async ({ call, calls }) => {
  const response = await call('push/status', { method: 'POST', body: { endpoint } });
  assert.equal(response.status, 200); assert.deepEqual((await response.json()).data, { subscribed: false });
  assert.equal(pushCalls(calls).length, 1);
  assert.equal(pushCalls(calls)[0].path, '/users/a/push-subscription-status');
}, { result: { subscribed: false, private: 'PRIVATE' } }));

test('upstream 409 is returned once without retry or leaking the upstream body', async () => harness(async ({ call, calls }) => {
  const response = await call('push/subscriptions', { method: 'POST', body: { endpoint, keys } });
  assert.equal(response.status, 409);
  const text = await response.text();
  assert.equal(JSON.parse(text).success, false); assert.ok(!text.includes('PRIVATE'));
  assert.equal(pushCalls(calls).length, 1);
}, { failure: 409 }));

test('malformed upstream JSON and service failures remain errors without private detail', async () => {
  for (const option of [{ invalidJson: true }, { failure: 500 }]) await harness(async ({ call, calls }) => {
    const response = await call('push/config');
    assert.equal(response.status, 502);
    const text = await response.text();
    assert.equal(JSON.parse(text).success, false); assert.ok(!text.includes('PRIVATE'));
    assert.equal(pushCalls(calls).length, 1);
  }, option);
});
