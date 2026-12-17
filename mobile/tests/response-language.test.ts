import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';
import { readLanguage } from '../src/response-language';

const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
type Call = { method: string; key: string | null; body?: unknown };
const write = { response_language: 'ja', expected_version: 0 };
const setting = { response_language: 'ja', version: 1 };
async function harness(run: (h: {
  call: (method?: string, body?: unknown, account?: string | null, path?: string, authenticated?: boolean) => Promise<Response>;
  calls: Call[];
}) => Promise<void>, options: { available?: boolean; data?: unknown; status?: number } = {}) {
  const calls: Call[] = [];
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    if (url.pathname === '/openapi.json') return json({ paths: {
      '/users/{user_id}/response-language': options.available === false ? { get: {} } : { get: {}, put: {} },
    } });
    if (url.pathname === '/users/a') return json({ user_id: 'a', user_name: 'Fixture' });
    if (url.pathname + url.search !== '/users/a/response-language') throw new Error('Unexpected upstream request');
    const method = init?.method ?? 'GET';
    calls.push({ method, key: new Headers(init?.headers).get('X-API-Key'),
      body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return json(options.data ?? (method === 'GET' ? { response_language: 'ko', version: 0, private: 'hidden' } : setting), options.status);
  };
  const server = createApi({ baseUrl: 'http://upstream.invalid', fetch: transport, secret: 't'.repeat(64),
    secureCookie: false, prototypeAccount: null }).listen(0, '127.0.0.1');
  await new Promise<void>(resolve => server.once('listening', resolve));
  const base = 'http://127.0.0.1:' + (server.address() as AddressInfo).port + '/api/v1/';
  const headers = { 'X-Mindmate-Request': '1', 'Content-Type': 'application/json' };
  try {
    const login = await fetch(base + 'auth/login', { method: 'POST', headers,
      body: JSON.stringify({ userId: 'a', apiKey: 'mk_test_a' }) });
    assert.equal(login.status, 200);
    const cookie = login.headers.get('set-cookie')!.split(';')[0];
    await run({ calls, call: (method = 'GET', body, account = 'a', path = 'response-language', authenticated = true) =>
      fetch(base + path, { method, headers: { ...headers, ...(authenticated ? { Cookie: cookie } : {}),
        ...(account === null ? {} : { 'X-Mindmate-Account': account }) }, body: JSON.stringify(body) }) });
  } finally { await new Promise<void>(resolve => server.close(() => resolve())); }
}

test('accepts precisely five language codes and nonnegative safe versions', () => {
  for (const response_language of ['ja', 'ko', 'zh', 'auto', 'en']) {
    const value = { response_language, version: 10 };
    assert.deepEqual(readLanguage({ ...value, extra: 'private' }), value);
  }
  for (const response_language of ['JA', 'jp', 'constructor', '__proto__', 'ko ', null, false, {}, ['ja']])
    assert.equal(readLanguage({ response_language, version: 0 }), null);
  for (const version of [undefined, null, false, '0', 0.1, -1, Infinity, Number.MAX_SAFE_INTEGER + 1])
    assert.equal(readLanguage({ response_language: 'ja', version }), null);
});

test('authenticated BFF scopes a response-language read and write to cookie identity', async () => harness(async ({ call, calls }) => {
  assert.equal((await (await call('GET', undefined, null, 'capabilities')).json()).data.responseLanguage, true);
  const response = await call('GET', undefined, null, 'response-language?user_id=b');
  assert.equal(response.headers.get('cache-control'), 'no-store');
  assert.deepEqual((await response.json()).data, { response_language: 'ko', version: 0 });
  assert.deepEqual((await (await call('PUT', write)).json()).data, setting);
  assert.deepEqual(calls, [{ method: 'GET', key: 'mk_test_a', body: undefined }, { method: 'PUT', key: 'mk_test_a', body: write }]);
}));

test('bad inputs, stale tab identities and missing logins never reach the language API', async () => harness(async ({ call, calls }) => {
  for (const method of ['GET', 'PUT']) {
    const body = method === 'GET' ? undefined : write;
    assert.equal((await call(method, body, 'a', 'response-language', false)).status, 401);
    assert.equal((await call(method, body, 'b')).status, 409);
  }
  assert.equal((await call('PUT', write, null)).status, 409);
  for (const body of [{ ...write, userId:'b' }, {}, { ...write, response_language:'fr' }, { ...write, expected_version:'1' },
    { ...write, expected_version:-1 }, { ...write, expected_version:true }, { response_language:'ko' }])
    assert.equal((await call('PUT', body)).status, 400);
  assert.equal(calls.length, 0);
}));

test('legacy API hides the setting if write is unavailable', async () => harness(async ({ call, calls }) => {
  assert.equal((await (await call('GET', undefined, null, 'capabilities')).json()).data.responseLanguage, false);
  assert.equal((await call()).status, 501);
  assert.equal((await call('PUT', write)).status, 501);
  assert.equal(calls.length, 0);
}, { available: false }));

test('rejects malformed or mismatched write acknowledgements', async () => {
  for (const data of [{}, { ...setting, response_language: 'ko' }, { ...setting, version: 0 }, { ...setting, version: 2 }])
    await harness(async ({ call }) => { assert.equal((await call('PUT', write)).status, 502); }, { data });
});
test('409 is passed through without exposing private upstream content or retrying', async () => harness(async ({ call, calls }) => {
  const response = await call('PUT', write);
  assert.equal(response.status, 409);
  assert.doesNotMatch(await response.text(), /PRIVATE/);
  assert.equal(calls.length, 1);
}, { status: 409, data: { detail: 'PRIVATE' } }));
