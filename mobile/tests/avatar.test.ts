import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';

const avatar = 'a'.repeat(32);
const idem = '2ce4b04f-8857-4bd5-bb2b-73da56506fa1';
const paths = {
  '/users/{user_id}/avatars': { get: {}, post: {} },
  '/users/{user_id}/avatars/{avatar_id}': { get: {}, delete: {} },
  '/users/{user_id}/avatars/current': { get: {} },
  '/users/{user_id}/avatars/selection': { put: {} },
};
const png = Buffer.alloc(32);
Buffer.from([137,80,78,71,13,10,26,10]).copy(png); png.write('IHDR', 12); png.writeUInt32BE(768, 16); png.writeUInt32BE(768, 20);

async function fixture(run: (f: {
  base: string; headers: Record<string,string>; sent: { path: string; method: string; headers: Headers; body: unknown }[];
}) => Promise<void>, options: { unsupported?: boolean; assetType?: string; assetBody?: Buffer; failure?: number } = {}) {
  const sent: { path: string; method: string; headers: Headers; body: unknown }[] = [];
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input));
    if (url.pathname === '/openapi.json') return Response.json({ paths: options.unsupported ? {} : paths });
    if (url.pathname === '/users/fixture') return Response.json({ user_id: 'fixture', user_name: 'Fixture' });
    sent.push({ path: url.pathname + url.search, method: init?.method ?? 'GET', headers: new Headers(init?.headers), body: init?.body });
    if (options.failure) return Response.json({ detail: 'private-provider-error-key' }, { status: options.failure });
    if (url.pathname.includes('/assets/')) return new Response(new Uint8Array(options.assetBody ?? png), { headers: { 'content-type': options.assetType ?? 'image/png' } });
    return Response.json({ selection: { avatar_id: avatar, revision: 1 }, selection_version: 2, avatar: { avatar_id: avatar }, avatars: [] });
  };
  const server = createApi({ baseUrl: 'https://fixture.invalid', secret: 'x'.repeat(32), secureCookie: false, fetch: transport }).listen(0, '127.0.0.1');
  await new Promise<void>(resolve => server.once('listening', resolve));
  const base = 'http://127.0.0.1:' + (server.address() as AddressInfo).port;
  try {
    const login = await fetch(base + '/api/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Mindmate-Request': '1' }, body: JSON.stringify({ userId: 'fixture', apiKey: 'fixture-private-key' }) });
    await run({ base, sent, headers: { Cookie: login.headers.get('set-cookie')!.split(';')[0], 'X-Mindmate-Request': '1', 'Content-Type': 'application/json' } });
  } finally { server.closeAllConnections(); await new Promise<void>(resolve => server.close(() => resolve())); }
}

test('avatar upload keeps exact bytes/MIME/idempotency and scopes the owner to the encrypted cookie', () => fixture(async ({base,headers,sent}) => {
  const upload = () => fetch(base + '/api/v1/avatars?name=' + encodeURIComponent('../테스트') + '&user_id=other', {
    method: 'POST', headers: {...headers, 'Content-Type': 'image/png', 'Idempotency-Key': idem}, body: png });
  for (let i = 0; i < 2; i++) {
    const response = await upload(); assert.equal(response.status, 202);
    assert.equal(sent.at(-1)?.path, '/users/fixture/avatars?name=' + encodeURIComponent('../테스트'));
    assert.equal(sent.at(-1)?.headers.get('X-API-Key'), 'fixture-private-key');
    assert.equal(sent.at(-1)?.headers.get('Idempotency-Key'), idem);
    assert.equal(sent.at(-1)?.headers.get('Content-Type'), 'image/png');
    assert.deepEqual(Buffer.from(sent.at(-1)?.body as Uint8Array), png);
    assert.equal((await response.text()).includes('fixture-private-key'), false);
  }
}));

test('avatar upload rejects missing authentication, cross-origin, unsupported types, missing key and >10MiB before upstream', () => fixture(async ({base,headers,sent}) => {
  const post = (extra: Record<string,string>, body: Buffer = png) => fetch(base + '/api/v1/avatars?name=test', {
    method: 'POST', headers: {...headers, 'Content-Type': 'image/png', 'Idempotency-Key': idem, ...extra}, body: new Uint8Array(body) });
  assert.equal((await post({Cookie:''})).status, 401);
  assert.equal((await post({Origin:'https://other.invalid'})).status, 403);
  assert.equal((await post({'Content-Type':'image/heic'})).status, 400);
  assert.equal((await post({'Idempotency-Key':''})).status, 400);
  assert.equal((await post({}, Buffer.alloc(10*1024*1024+1))).status, 413);
  assert.equal(sent.length, 0);
}));

test('avatar selection/current/detail/delete use fixed account paths and validate optimistic version', () => fixture(async ({base,headers,sent}) => {
  const put = (body: unknown) => fetch(base + '/api/v1/avatars/selection', {method:'PUT',headers,body:JSON.stringify(body)});
  for (const body of [{avatar_id:avatar}, {avatar_id:avatar,selection_version:-1}, {avatar_id:'../other',selection_version:0}]) assert.equal((await put(body)).status,400);
  assert.equal(sent.length,0);
  for (const id of [avatar,null]) {
    assert.equal((await put({avatar_id:id,selection_version:1,user_id:'other'})).status,200);
    assert.deepEqual(JSON.parse(String(sent.at(-1)?.body)),{avatar_id:id,selection_version:1});
  }
  for (const suffix of ['', '/current', '/'+avatar]) {
    assert.equal((await fetch(base+'/api/v1/avatars'+suffix+'?user_id=other',{headers})).status,200);
    assert.equal(sent.at(-1)?.path,'/users/fixture/avatars'+suffix);
  }
  assert.equal((await fetch(base+'/api/v1/avatars/'+avatar,{method:'DELETE',headers})).status,200);
  assert.equal(sent.at(-1)?.method,'DELETE');
  assert.equal(sent.at(-1)?.body,undefined);
}));

test('avatar assets are bounded authenticated PNG with no remote URL fetching, including Vercel rewrite', () => fixture(async ({base,headers,sent}) => {
  for (const path of ['/api/v1/avatars/'+avatar+'/assets/idle.png?url=https://evil.invalid/private', '/api?__path='+encodeURIComponent('/v1/avatars/'+avatar+'/assets/talk_1.png')]) {
    const response=await fetch(base+path,{headers}); assert.equal(response.status,200);
    assert.equal(response.headers.get('content-type'),'image/png');
    assert.equal(response.headers.get('cache-control'),'private, no-store');
    assert.match(response.headers.get('vary') ?? '',/Cookie/);
    assert.deepEqual(Buffer.from(await response.arrayBuffer()),png);
    assert.match(sent.at(-1)?.path ?? '',/^\/users\/fixture\/avatars\/[a-f0-9]{32}\/assets\/(idle|talk_1)\.png$/);
  }
  const before=sent.length;
  assert.equal((await fetch(base+'/api/v1/avatars/'+avatar+'/assets/other.png',{headers})).status,400);
  assert.equal((await fetch(base+'/api/v1/avatars/not-an-id/assets/idle.png',{headers})).status,400);
  assert.equal((await fetch(base+'/api/v1/avatars/'+avatar+'/assets/idle.png')).status,401);
  assert.equal(sent.length,before);
}));

test('avatar capability absence fails closed', () => fixture(async ({base,headers,sent}) => {
  const caps=await (await fetch(base+'/api/v1/capabilities',{headers})).json(); assert.equal(caps.data.avatars,false);
  assert.equal((await fetch(base+'/api/v1/avatars',{headers})).status,501); assert.equal(sent.length,0);
}, {unsupported:true}));

for (const status of [409,503]) test('avatar upstream '+status+' preserves status semantics without leaking detail', () => fixture(async ({base,headers}) => {
  const response=await fetch(base+'/api/v1/avatars/selection',{method:'PUT',headers,body:JSON.stringify({avatar_id:avatar,selection_version:1})});
  assert.equal(response.status,status===503?502:status); assert.equal((await response.text()).includes('private-provider-error-key'),false);
}, {failure:status}));

test('avatar proxy refuses HTML disguised as an asset', () => fixture(async ({base,headers}) => {
  const response=await fetch(base+'/api/v1/avatars/'+avatar+'/assets/idle.png',{headers});
  assert.equal(response.status,500); assert.equal((await response.text()).includes('<script'),false);
}, {assetType:'text/html',assetBody:Buffer.from('<script>alert(1)</script>')}));
