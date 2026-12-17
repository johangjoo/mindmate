import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';
import { dateInZone, taskWhen, tomorrowInZone } from '../src/utils/dates';
import type { Task } from '../src/mobile-types';

const schema = { paths: {
  '/users/{user_id}/profile': { get: {}, patch: {} },
  '/users/{user_id}/instructions': { get: {}, post: {} },
  '/users/{user_id}/instructions/generate': { post: {} },
  '/users/{user_id}/instructions/edit': { post: {} },
  '/users/{user_id}/instructions/{preset_id}/apply': { post: {} },
  '/users/{user_id}/instructions/{preset_id}': { delete: {} },
  '/users/{user_id}/memory-pending/status': { get: {} },
  '/users/{user_id}/facts': { get: {} }, '/users/{user_id}/sessions': { get: {} },
  '/users/{user_id}/usage-sessions': { get: {} },
  '/users/{user_id}/facts/{memory_id}': { delete: {}, patch: {} },
  '/users/{user_id}/future-tasks': { get: { parameters: [
    { name: 'bucket', in: 'query', schema: { enum: ['all', 'pending_upcoming', 'pending_overdue'] } },
    { name: 'offset', in: 'query', schema: { type: 'integer' } },
  ] } }, '/users/{user_id}/future-tasks/{task_id}': { patch: {}, delete: {} },
  '/users/{user_id}/sessions/{session_id}/extract': { post: {} },
  '/users/{user_id}/device': { get: {}, delete: {} }, '/users/{user_id}/device/pair': { post: {} },
  '/users/{user_id}/proactive-settings': { get: {}, put: {} }, '/users/{user_id}/reminder-deliveries': { get: {} },
} };
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
const presetId = '1724682c-70f4-44b9-8424-2ea94301ad7e';
const draft = { user_name: '서진', robot_name: '봄이', purpose: '공부 도우미', additional: '반말' };
const preset = { ...draft, title: '지시사항 1', persona: '먼저 핵심 개념을 한 문장으로 설명해.' };
const selected = { user_name: preset.user_name, robot_name: preset.robot_name, persona: preset.persona, version: 'd'.repeat(64) };
const editing = { source_id:presetId, expected_version:selected.version, user_name:selected.user_name,
  robot_name:selected.robot_name, title:preset.title, persona:selected.persona, document_source_id:null, use_memory:false };
const expectedAccount = { 'X-Mindmate-Account': 'a' };

test('task management pages keep upcoming and overdue queries separate and account scoped', async () => harness(async ({ call, cookie, calls }) => {
  for (const bucket of ['pending_upcoming', 'pending_overdue']) {
    assert.equal((await call('tasks?bucket=' + bucket + '&limit=100&offset=100&user_id=b', 'GET', undefined, cookie)).status, 200);
    assert.equal(calls.at(-1)?.path, '/users/a/future-tasks?bucket=' + bucket + '&limit=100&offset=100');
  }
  assert.equal((await call('tasks', 'GET', undefined, cookie)).status, 200);
  assert.equal(calls.at(-1)?.path, '/users/a/future-tasks?limit=500');
}));
test('task pagination rejects invalid buckets, unbounded sizes, and malformed offsets', async () => harness(async ({ call, cookie, calls }) => {
  for (const query of ['bucket=all', 'bucket=pending_upcoming&limit=501', 'bucket=pending_overdue&offset=-1', 'bucket=pending_overdue&offset=1.5', 'bucket=pending_overdue&offset=1&offset=2']) {
    const before = calls.length;
    assert.equal((await call('tasks?' + query, 'GET', undefined, cookie)).status, 400);
    assert.equal(calls.length, before);
  }
}));
test('old server without bucket parameters cannot silently misclassify task pages', async () => harness(async ({ call, cookie, calls }) => {
  const response = await call('tasks?bucket=pending_overdue&offset=0', 'GET', undefined, cookie);
  assert.equal(response.status, 501);
  assert.equal(calls.some(c => c.path.includes('future-tasks?bucket')), false);
  assert.equal((await call('tasks', 'GET', undefined, cookie)).status, 200);
  assert.equal(calls.at(-1)?.path, '/users/a/future-tasks?limit=500');
}, { oldTaskPages: true }));

test('delivery receipt uses cookie identity and never accepts a task delete instruction', async () => harness(async ({ call, calls, cookie }) => {
  const result = await call('deliveries/test-delivery/received', 'POST', { userId: 'b', task_id: 999 }, cookie);
  assert.equal(result.status, 200);
  assert.equal(calls.at(-1)?.path, '/users/a/reminder-deliveries/test-delivery/received');
  assert.equal(calls.at(-1)?.key, 'mk_test_a');
  assert.equal(calls.at(-1)?.body, undefined);
  assert.equal((await call('deliveries/test-delivery/received', 'POST')).status, 401);
}, { contract: true }));
async function harness(run: (h: { call: (path: string, method?: string, body?: unknown, cookie?: string, headers?: Record<string,string>) => Promise<Response>; calls: { path: string; method: string; key: string | null; body: any }[]; cookie: string }) => Promise<void>, overrides: { fail?: string; contract?: boolean; schemaFail?: boolean; maliciousProfile?: boolean; editMissing?: boolean; prototype?: boolean; oldTaskPages?: boolean; pdfPages?:number; pdfError?:{status:number; code:string} } = {}) {
  const calls: { path: string; method: string; key: string | null; body: any }[] = [];
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input)); const method = init?.method ?? 'GET'; const key = new Headers(init?.headers).get('X-API-Key');
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path: url.pathname + url.search, method, key, body });
    if (url.pathname === '/openapi.json') {
      if (overrides.schemaFail) throw new Error('network');
      const copy = structuredClone(schema);
      if (overrides.oldTaskPages) copy.paths['/users/{user_id}/future-tasks'].get.parameters = [];
      if (overrides.editMissing) delete (copy.paths['/users/{user_id}/facts/{memory_id}'] as any).patch;
      if (overrides.editMissing) delete (copy.paths['/users/{user_id}/instructions/edit'] as any).post;
      if (overrides.editMissing) delete (copy.paths['/users/{user_id}/instructions/{preset_id}'] as any).delete;
      return json(copy);
    }
    const uid = url.pathname.split('/')[2];
    if (key !== 'mk_test_' + uid) return json({ detail: 'PRIVATE ERROR SHOULD NOT LEAK' }, 401);
    if (overrides.fail === method + ' ' + url.pathname) return json({ detail: 'mk_private_key_upstream_stack' }, 500);
    if (url.pathname === '/users/' + uid) return json({ user_id: overrides.maliciousProfile ? 'wrong' : uid, user_name: uid, api_key: 'must-not-be-returned' });
    if (url.pathname.startsWith('/users/' + uid + '/instructions')) {
      if (overrides.pdfError) return new Response('private error body', {status:overrides.pdfError.status,
        headers:{'X-MindMate-PDF-Error':overrides.pdfError.code}});
      if (url.pathname.endsWith('/generate')) return json({ persona: preset.persona, private_data: true });
      if (url.pathname.endsWith('/edit')) {
        if (body.expected_version !== selected.version) return json({detail:'conflict'},409);
        const docs = body.documents ?? (body.document_source_id ? [{name:'기존.pdf'}] : undefined);
        return json({profile:{...selected, user_id:uid}, items:[{id:presetId, ...preset, private_field:true,
          documents:docs?.map((f: { name:string }) => ({ name:f.name, pages:39, data:'private-raw' })),
          use_memory:docs ? body.use_memory : undefined}]});
      }
      if (method === 'POST' && url.pathname.endsWith('/instructions')) return json({ id: presetId, ...body, private_field: true,
        documents: body.documents?.map((file: { name:string }) => ({ name:file.name, pages:overrides.pdfPages ?? 2, data:'private-raw' })) });
      if (url.pathname.endsWith('/apply') && body.expected_version !== selected.version) return json({ detail: 'conflict' }, 409);
      return json({ profile: { ...selected, user_id: uid, private_data: 'private' },
        items: method === 'DELETE' ? [] : [{ id: presetId, ...preset, private_field: 2 }] });
    }
    if (url.pathname.endsWith('/profile')) {
      if (method === 'PATCH' && body.expected_version !== 'a'.repeat(64)) return json({}, 409);
      return json({user_id: uid, user_name: body?.user_name ?? uid, robot_name: body?.robot_name ?? null,
        persona: body?.persona ?? null, version: 'a'.repeat(64), private_field: true});
    }
    if (url.pathname.endsWith('/memory-pending/status')) return json({ pending_count: 6, batch_size: 5, private_field: true });
    if (method === 'GET' && url.pathname.endsWith('/facts')) return json([{ memory_id: 1, user_id: uid, content: 'fixture ' + uid }]);
    if (method === 'GET' && url.pathname.endsWith('/sessions')) return json([]);
    if (method === 'GET' && url.pathname.endsWith('/usage-sessions')) return json({ items: [{ usage_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', user_id: uid, started_at: '2026-11-22T00:00:00Z', duration_seconds: 65, status: 'completed' }], next_cursor: null });
    if (method === 'GET' && url.pathname.endsWith('/future-tasks')) return json([]);
    if (url.pathname.endsWith('/facts/404')) return json({ detail: 'not found' }, 404);
    if (url.pathname.endsWith('/future-tasks/409')) return json({ detail: 'revision mismatch' }, 409);
    return json(body ?? { deleted: true });
  };
  const app = createApi({ baseUrl: 'http://upstream.invalid', secret: 'a'.repeat(64), fetch: transport, companionContract: overrides.contract ?? false, secureCookie: false, prototypeAccount: overrides.prototype ? { userId: 'a', apiKey: 'mk_test_a' } : null });
  const server = app.listen(0, '127.0.0.1');
  await new Promise<void>(resolve => server.once('listening', resolve));
  const base = 'http://127.0.0.1:' + (server.address() as AddressInfo).port;
  const call = (path: string, method = 'GET', body?: unknown, cookie?: string, extra?: Record<string,string>) => fetch(base + '/api/v1/' + path, {
    method, headers: { 'X-Mindmate-Request': '1', 'Content-Type': 'application/json', ...(cookie ? { Cookie: cookie } : {}), ...extra },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  try {
    const login = await call('auth/login', 'POST', { userId: 'a', apiKey: 'mk_test_a' });
    const cookie = login.headers.get('set-cookie')?.split(';')[0] ?? '';
    await run({ call, calls, cookie });
  } finally { await new Promise<void>((resolve, reject) => server.close(e => e ? reject(e) : resolve())); }
}

test('instructions support requires every method and blocks generation on a partial server', async () => harness(async ({ call, cookie, calls }) => {
  const caps = (await (await call('capabilities', 'GET', undefined, cookie)).json()).data;
  assert.equal(caps.instructions, false);
  assert.equal(caps.instructionEdit, false);
  assert.equal((await call('instructions/generate', 'POST', draft, cookie, expectedAccount)).status, 501);
  assert.equal((await call('instructions/edit', 'POST', editing, cookie, expectedAccount)).status, 501);
  assert.equal(calls.some(c => c.path.includes('instructions')), false);
}, { editMissing: true }));

test('instructions map each operation to the signed-in user and filter private server fields', async () => harness(async ({ call, cookie, calls }) => {
  const send = async (path: string, method: string, body?: unknown) => {
    const response = await call(path, method, body, cookie, expectedAccount);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('cache-control'), 'no-store');
    assert.deepEqual(calls.at(-1), {path:'/users/a/' + path, method, key:'mk_test_a', body});
    return (await response.json()).data;
  };
  const caps = (await (await call('capabilities', 'GET', undefined, cookie)).json()).data;
  assert.equal(caps.instructions, true);
  assert.equal(caps.instructionEdit, true);
  const library = {items:[{ id: presetId, ...preset }], profile:selected};
  assert.deepEqual(await send('instructions','GET'), library);
  assert.deepEqual(await send('instructions/generate','POST',draft), { persona:preset.persona });
  assert.deepEqual(await send('instructions','POST',preset), library.items[0]);
  assert.deepEqual(await send('instructions/edit','POST',editing), library);
  assert.equal((await call('instructions/edit','POST',{...editing,expected_version:'b'.repeat(64)},cookie,expectedAccount)).status,409);
  const apply = 'instructions/' + presetId + '/apply';
  assert.deepEqual(await send(apply,'POST',{ expected_version:selected.version }), library);
  assert.equal((await call(apply,'POST',{ expected_version:'f'.repeat(64) },cookie,expectedAccount)).status, 409);
  assert.deepEqual(await send('instructions/' + presetId,'DELETE'), {items:[],profile:selected});
}));

test('edits send only a document source or only new PDF data, scoped to the active account', async () => harness(async ({call,cookie,calls}) => {
  const bytes = Buffer.alloc(100 * 1024);
  bytes.write('%PDF-1.7\n');
  const documents = [{name:'새.pdf', data:bytes.toString('base64')}];
  const upload = {...editing, documents};
  assert.equal((await call('instructions/edit','POST',upload)).status,401);
  assert.equal((await call('instructions/edit','POST',upload,cookie,{'X-Mindmate-Account':'b'})).status,409);
  assert.equal((await call('instructions/edit','POST',{...upload,document_source_id:presetId},cookie,expectedAccount)).status,400);
  assert.equal(calls.some(c => c.path.includes('/instructions')), false);
  for (const [body,name] of [[upload,'새.pdf'],[{...editing,document_source_id:presetId,use_memory:true},'기존.pdf']] as const) {
    const response = await call('instructions/edit','POST',body,cookie,expectedAccount);
    assert.equal(response.status,200);
    assert.deepEqual(calls.at(-1),{path:'/users/a/instructions/edit',method:'POST',key:'mk_test_a',body});
    assert.deepEqual((await response.json()).data,{profile:selected,items:[{id:presetId,...preset,
      documents:[{name,pages:39}],use_memory:body.use_memory}]});
  }
}));

test('instruction uploads accept three separately padded PDFs totaling 6 MiB and expose metadata only', async () => harness(async ({ call, cookie, calls }) => {
  const bytes = Buffer.alloc(2 * 1024 * 1024);
  bytes.write('%PDF-1.7\n');
  const data = bytes.toString('base64');
  const documents = ['공고.pdf', 'CV.PDF', '포트폴리오.pdf'].map(name => ({ name, data }));
  const files = { documents, use_memory:false };
  const response = await call('instructions/generate', 'POST', { ...draft, ...files }, cookie, expectedAccount);
  assert.equal(response.status, 200);
  assert.deepEqual((await response.json()).data, { persona:preset.persona });
  const saved = await call('instructions', 'POST', { ...preset, ...files }, cookie, expectedAccount);
  assert.equal(saved.status, 200);
  assert.deepEqual((await saved.json()).data, { id:presetId, ...preset, use_memory:false,
    documents:documents.map(d => ({ name:d.name, pages:2 })) });
  const uploads = calls.filter(c => c.path.includes('instructions'));
  assert.deepEqual(uploads.map(c => c.path), ['/users/a/instructions/generate','/users/a/instructions']);
  for (const upload of uploads) {
    assert.equal(upload.key,'mk_test_a');
    assert.deepEqual(upload.body.documents, documents);
    assert.equal(upload.body.use_memory,false);
  }
}));

test('a single PDF can fill the whole 60 page budget, with no raw data in replies', async () => {
  for (const pages of [39,60,61]) await harness(async ({call,cookie}) => {
    const file = {name:'면접.pdf',data:Buffer.from('%PDF-1.7 test').toString('base64')};
    const r = await call('instructions','POST',{...preset,documents:[file],use_memory:false},cookie,expectedAccount);
    assert.equal(r.status,pages>60 ? 502 : 200);
    if (r.ok) assert.deepEqual((await r.json()).data.documents,[{name:file.name,pages}]);
  },{pdfPages:pages});
});

test('only allowlisted PDF error codes matching the status reach the editor', async () => {
  for (const [status,code,expected] of [[413,'PDF_PAGE_LIMIT','PDF_PAGE_LIMIT'],[422,'PDF_PASSWORD','PDF_PASSWORD'],
      [422,'PDF_TEXT_LIMIT','UPSTREAM_ERROR'],[413,'invalid detail','UPSTREAM_ERROR']] as const) {
    await harness(async ({call,cookie}) => {
      for (const [path,body] of [['instructions/generate',draft],['instructions/edit',editing]] as const) {
        const r = await call(path,'POST',body,cookie,expectedAccount);
        assert.equal(r.status,status);
        const payload = await r.json();
        assert.equal(payload.code,expected);
        assert.doesNotMatch(JSON.stringify(payload),/private error body|invalid detail/);
      }
    },{pdfError:{status,code}});
  }
});

test('document size allowances apply only to create, edit and generate for the current account', async () => harness(async ({ call, cookie, calls }) => {
  const bytes = Buffer.alloc(3 * 1024 * 1024);
  bytes.write('%PDF-1.7\n');
  const first = { name:'1.pdf', data:bytes.toString('base64') };
  const second = { name:'2.pdf', data:Buffer.concat([bytes,Buffer.alloc(1)]).toString('base64') };
  const body = { ...draft, use_memory:true, documents:[first,second] };
  assert.equal((await call('instructions/generate','POST',body,cookie,expectedAccount)).status,400);
  assert.equal((await call('instructions/edit','POST',{...editing,documents:body.documents},cookie,expectedAccount)).status,400);
  const oversized = await call('instructions','POST',{ ...preset, ...body, purpose:'z'.repeat(65536) },cookie,expectedAccount);
  assert.equal(oversized.status,413);
  assert.doesNotMatch(await oversized.text(),/1\.pdf|JVBER/);
  const large = { expected_version:selected.version, padding:'x'.repeat(65536) };
  assert.equal((await call('instructions/' + presetId + '/apply','POST',large,cookie,expectedAccount)).status,400);
  assert.equal((await call('profile/preferences','PATCH',large,cookie,expectedAccount)).status,400);
  assert.equal((await call('instructions','POST',large,cookie,{'X-Mindmate-Account':'b'})).status,409);
  assert.equal(calls.some(c => c.path.includes('instructions') || c.path.endsWith('/profile')), false);
}));

test('instructions reject mismatched accounts, untrusted paths and invalid bodies before dispatch', async () => harness(async ({ call, cookie, calls }) => {
  const path = 'instructions/generate';
  assert.equal((await call(path, 'POST', draft)).status, 401);
  assert.equal((await call(path, 'POST', draft, cookie)).status, 409);
  assert.equal((await call('instructions', 'GET', undefined, cookie, {'X-Mindmate-Account':'b'})).status, 409);
  for (const body of [{...draft,user_id:'b'}, {...draft,additional:'x'.repeat(1501)}, {...draft,purpose:' '}, {...draft,robot_name:null}]) {
    assert.equal((await call(path,'POST',body,cookie,expectedAccount)).status, 400);
  }
  assert.equal((await call('instructions?user_id=b','GET',undefined,cookie,expectedAccount)).status, 400);
  assert.equal((await call('instructions/unknown','DELETE',undefined,cookie,expectedAccount)).status, 400);
  assert.equal((await call('instructions/' + presetId + '/apply','POST',{expected_version:'0'},cookie,expectedAccount)).status, 400);
  assert.equal(calls.some(c => c.path.includes('instructions')), false);
}));

test('generation does not retry a failed paid call or return server error details', async () => harness(async ({ call, cookie, calls }) => {
  const response = await call('instructions/generate', 'POST', draft, cookie, expectedAccount);
  assert.equal(response.status, 502);
  assert.doesNotMatch(await response.text(), /mk_private/);
  assert.equal(calls.filter(c => c.path.endsWith('/generate')).length, 1);
}, { fail:'POST /users/a/instructions/generate' }));

test('profile edit preserves revision and uses the signed-in account', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('profile/preferences')).status, 401);
  const path = 'profile/preferences?userId=b';
  const initial = (await (await call(path, 'GET', undefined, cookie)).json()).data;
  assert.deepEqual(initial, {user_name:'a', robot_name:null, persona:null, version:'a'.repeat(64)});
  const edit = {user_name:'호칭', robot_name:'로봇', persona:'존댓말', expected_version:initial.version};
  const mismatch = { 'X-Mindmate-Account': 'another-user' };
  assert.equal((await call(path, 'GET', undefined, cookie, mismatch)).status, 409);
  assert.equal((await call(path, 'PATCH', edit, cookie, mismatch)).status, 409);
  const saved = await call(path, 'PATCH', {...edit, user_id:'b', api_key:'ignored'}, cookie);
  assert.equal(saved.status, 200);
  assert.deepEqual(calls.at(-1), {path:'/users/a/profile', method:'PATCH', key:'mk_test_a', body:edit});
  assert.equal((await saved.json()).data.persona, '존댓말');
  assert.equal((await call(path, 'PATCH', {...edit, expected_version:'b'.repeat(64)}, cookie)).status, 409);
  assert.equal((await call(path, 'PATCH', {...edit, persona:'  '}, cookie)).status, 400);
}));
test('memory progress returns only signed-in queue counts and has no write operation', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('memory-pending')).status, 401);
  assert.deepEqual((await (await call('memory-pending?userId=b','GET',undefined,cookie)).json()).data,
    {pending_count:6, batch_size:5});
  assert.equal(calls.at(-1)?.path, '/users/a/memory-pending/status');
  assert.equal((await call('memory-pending', 'POST', {}, cookie)).status, 404);
}));
test('login uses HttpOnly encrypted cookie, never returns API key', async () => harness(async ({ call }) => {
  const res = await call('auth/login', 'POST', { userId: 'b', apiKey: 'mk_test_b' });
  const cookie = res.headers.get('set-cookie')!;
  assert.match(cookie, /HttpOnly/); assert.match(cookie, /SameSite=Strict/);
  assert.ok(!cookie.includes('mk_test_b'));
  const body = await res.text(); assert.ok(!body.includes('apiKey')); assert.ok(!body.includes('must-not-be-returned'));
}));
test('simultaneous users keep separate upstream identity and key', async () => harness(async ({ call, cookie }) => {
  const loginB = await call('auth/login', 'POST', { userId: 'b', apiKey: 'mk_test_b' });
  const b = loginB.headers.get('set-cookie')!.split(';')[0];
  const [ra, rb] = await Promise.all([call('facts', 'GET', undefined, cookie), call('facts', 'GET', undefined, b)]);
  assert.equal((await ra.json()).data[0].user_id, 'a');
  assert.equal((await rb.json()).data[0].user_id, 'b');
}));
test('unauthenticated and tampered cookie requests cannot read data', async () => harness(async ({ call, cookie }) => {
  assert.equal((await call('facts')).status, 401);
  const [name, value] = cookie.split('=');
  assert.equal((await call('facts', 'GET', undefined, name + '=' + (value[0] === 'A' ? 'B' : 'A') + value.slice(1))).status, 401);
}));
test('usage history uses cookie identity, validates pagination, and exposes no write route', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('usage')).status, 401);
  const cursor = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
  const response = await call('usage?userId=b&before='+cursor, 'GET', undefined, cookie);
  assert.equal(response.status, 200);
  assert.equal((await response.json()).data.items[0].user_id, 'a');
  assert.equal(calls.at(-1)?.path, '/users/a/usage-sessions?limit=20&before='+cursor);
  assert.equal((await call('usage?before=invalid', 'GET', undefined, cookie)).status, 400);
  assert.equal((await call('usage', 'PUT', {}, cookie)).status, 404);
}));
test('usage backend failure is not shown as an empty history', async () => harness(async ({ call, cookie }) => {
  assert.equal((await call('usage','GET',undefined,cookie)).status,502);
}, { fail:'GET /users/a/usage-sessions' }));
test('failed auth is never upgraded to a session', async () => harness(async ({ call }) => {
  const r = await call('auth/login', 'POST', { userId: 'a', apiKey: 'wrong' });
  assert.equal(r.status, 401); assert.equal(r.headers.get('set-cookie'), null);
}));
test('upstream outage cannot create a session', async () => harness(async ({ call }) => {
  const r = await call('auth/login', 'POST', { userId: 'a', apiKey: 'mk_test_a' });
  assert.equal(r.status, 502); assert.equal(r.headers.get('set-cookie'), null);
}, { fail: 'GET /users/a' }));
test('profile must match requested user', async () => harness(async ({ call }) => {
  const r = await call('auth/login', 'POST', { userId: 'a', apiKey: 'mk_test_a' });
  assert.equal(r.status, 502);
}, { maliciousProfile: true }));
test('browser cannot choose upstream or impersonate through query', async () => harness(async ({ call, calls, cookie }) => {
  await call('facts?userId=b&baseUrl=http://evil.invalid', 'GET', undefined, cookie);
  assert.equal(calls.at(-1)?.path, '/users/a/facts?include_expired=true');
  assert.equal(calls.at(-1)?.key, 'mk_test_a');
}));
test('cross-origin mutation rejected before forwarding', async () => harness(async ({ call, calls, cookie }) => {
  const count = calls.length;
  const r = await call('facts/1', 'DELETE', { confirm: true }, cookie, { Origin: 'https://evil.invalid' });
  assert.equal(r.status, 403); assert.equal(calls.length, count);
}));
test('mutation requires non-simple header', async () => harness(async ({ call, cookie }) => {
  assert.equal((await call('facts/1', 'DELETE', { confirm: true }, cookie, { 'X-Mindmate-Request': '' })).status, 403);
}));
test('delete requires explicit confirmation', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('facts/1', 'DELETE', {}, cookie)).status, 400);
  assert.ok(!calls.some(c => c.method === 'DELETE'));
}));
test('delete upstream failure is not success and does not leak response body', async () => harness(async ({ call, cookie }) => {
  const r = await call('facts/1', 'DELETE', { confirm: true }, cookie);
  assert.equal(r.status, 502);
  const body = await r.text(); assert.ok(!body.includes('mk_private')); assert.equal(JSON.parse(body).success, false);
}, { fail: 'DELETE /users/a/facts/1' }));
test('404 on delete remains 404', async () => harness(async ({ call, cookie }) => {
  assert.equal((await call('facts/404', 'DELETE', { confirm: true }, cookie)).status, 404);
}));
test('edit fails closed when server schema lacks PATCH', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('facts/1', 'PATCH', { content: 'new' }, cookie)).status, 501);
  assert.ok(!calls.some(c => c.method === 'PATCH'));
}, { editMissing: true }));

test('memory edit sends original content and strips identity and unsupported fields', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('facts/1','PATCH',{content:'new'},cookie)).status,400);
  assert.equal((await call('facts/1','PATCH',{content:'new',expected_content:'old',userId:'b',summary_for_prompt:'injected'},cookie)).status,200);
  assert.equal(calls.at(-1)?.path,'/users/a/facts/1');
  assert.deepEqual(calls.at(-1)?.body,{content:'new',expected_content:'old'});
}));

test('task deletion requires confirmation and revision and preserves upstream conflict', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('tasks/1','DELETE',{confirm:true,revision:0})).status,401);
  for (const body of [{revision:0},{confirm:true},{confirm:true,revision:-1}]) {
    assert.equal((await call('tasks/1','DELETE',body,cookie)).status,400);
  }
  assert.equal((await call('tasks/1','DELETE',{confirm:true,revision:2,userId:'b'},cookie)).status,200);
  assert.equal(calls.at(-1)?.path,'/users/a/future-tasks/1');
  assert.deepEqual(calls.at(-1)?.body,{revision:2});
  assert.equal((await call('tasks/409','DELETE',{confirm:true,revision:2},cookie)).status,409);
}, {contract:true}));

test('failed task deletion remains a failure', async () => harness(async ({ call, cookie }) => {
  assert.equal((await call('tasks/1','DELETE',{confirm:true,revision:0},cookie)).status,502);
}, {contract:true,fail:'DELETE /users/a/future-tasks/1'}));
test('schema unavailable disables mutation', async () => harness(async ({ call, cookie }) => {
  assert.equal((await call('facts/1', 'DELETE', { confirm: true }, cookie)).status, 501);
}, { schemaFail: true }));
test('no speculative companion API is called by default', async () => harness(async ({ call, cookie, calls }) => {
  assert.equal((await call('settings', 'GET', undefined, cookie)).status, 501);
  assert.ok(!calls.some(c => c.path.includes('proactive-settings')));
}));
test('old demo, global config, and destructive bulk routes are absent', async () => harness(async ({ call, cookie }) => {
  for (const route of ['robot/status', 'server/config', 'facts/extract-all?reset=true']) {
    assert.equal((await call(route, 'GET', undefined, cookie)).status, 404);
  }
}));
test('reads do not extract or build memory cache', async () => harness(async ({ call, cookie, calls }) => {
  for (const path of ['profile', 'facts', 'sessions', 'tasks', 'capabilities']) assert.equal((await call(path, 'GET', undefined, cookie)).status, 200);
  assert.ok(!calls.some(c => /extract|memory-pack/.test(c.path)));
}));
test('settings preserve overnight intervals and settings revision', async () => harness(async ({ call, cookie, calls }) => {
  const body = { enabled: true, timezone: 'Asia/Seoul', windows: [{ day: 1, start: '22:00', end: '02:00' }], pause_until: null, settings_version: 3 };
  assert.equal((await call('settings', 'PUT', body, cookie)).status, 200);
  assert.deepEqual(calls.at(-1)?.body, body);
}, { contract: true }));
test('invalid timezone, equal time range and missing revision rejected', async () => harness(async ({ call, cookie }) => {
  const good = { enabled: true, timezone: 'Asia/Seoul', windows: [], pause_until: null, settings_version: 3 };
  for (const body of [{ ...good, timezone: 'invalid' }, { ...good, settings_version: undefined }, { ...good, windows: [{ day: 1, start: '22:00', end: '22:00' }] }]) {
    assert.equal((await call('settings', 'PUT', body, cookie)).status, 400);
  }
}, { contract: true }));
test('date-only task remains date-only and revision conflict is explicit', async () => harness(async ({ call, cookie, calls }) => {
  const b = { title: 'date only', due_date: '2099-05-04', due_time: null, status: 'pending', revision: 2 };
  assert.equal((await call('tasks/1', 'PATCH', b, cookie)).status, 200);
  assert.equal(calls.at(-1)?.body.time_precision, 'date');
  assert.equal(calls.at(-1)?.body.due_time, null);
  assert.equal((await call('tasks/409', 'PATCH', b, cookie)).status, 409);
  assert.equal((await call('tasks/1', 'PATCH', { ...b, due_date: '2099-02-30' }, cookie)).status, 400);
  const before = calls.length;
  assert.equal((await call('tasks/1', 'PATCH', { ...b, due_date: null }, cookie)).status, 400);
  assert.ok(!calls.slice(before).some(c => c.method === 'PATCH'));
}, { contract: true }));
test('logout clears cookie and API responses are never cacheable', async () => harness(async ({ call, cookie }) => {
  const r = await call('auth/logout', 'POST', undefined, cookie);
  assert.match(r.headers.get('set-cookie')!, /Expires=Thu, 01 Jan 1970/);
  assert.equal(r.headers.get('cache-control'), 'no-store');
}));
test('date helpers use local calendar and preserve unknown time', () => {
  const now = new Date('2026-11-09T16:00:00Z');
  assert.equal(dateInZone(now, 'Asia/Seoul'), '2026-11-10');
  const t = { status: 'pending', due_date: '2026-11-10', due_time: null, scheduled_at: null, timezone: 'Asia/Seoul' } as Task;
  assert.equal(taskWhen(t), '2026-11-10');
  assert.equal(dateInZone(new Date(tomorrowInZone('Asia/Seoul', now)), 'Asia/Seoul'), '2026-11-11');
});

test('empty configured session secret is rejected', () => {
  assert.throws(() => createApi({ secret: '' }), /SESSION_SECRET/);
});

test('prototype default creates a verified session without exposing its key', async () => harness(async ({ call }) => {
  const auth = await call('auth');
  assert.deepEqual((await auth.json()).data, { authenticated: false, defaultAvailable: true });
  const r = await call('auth/default', 'POST', { userId: 'b', apiKey: 'mk_test_b' });
  assert.equal(r.status, 200);
  const raw = await r.text(); assert.ok(!raw.includes('mk_test'));
  assert.equal(JSON.parse(raw).data.userId, 'a');
  const cookie = r.headers.get('set-cookie')!.split(';')[0];
  assert.equal((await (await call('profile', 'GET', undefined, cookie)).json()).data.userId, 'a');
}, { prototype: true }));
test('prototype access is opt-in and cannot hide upstream authentication failure', async () => {
  await harness(async ({ call }) => { assert.equal((await call('auth/default', 'POST')).status, 404); });
  await harness(async ({ call }) => {
    const r = await call('auth/default', 'POST');
    assert.equal(r.status, 502); assert.equal(r.headers.get('set-cookie'), null);
  }, { prototype: true, fail: 'GET /users/a' });
});
test('Vercel internal rewrite preserves authentication and routing', async () => harness(async ({ call, cookie }) => {
  const r = await call('unused?__path=%2Fv1%2Ffacts', 'GET', undefined, cookie);
  assert.equal(r.status, 200); assert.equal((await r.json()).data[0].user_id, 'a');
  const bad = await call('unused?__path=https%3A%2F%2Fevil.invalid', 'GET', undefined, cookie);
  assert.equal(bad.status, 400);
}));


// Weekly hourly settings: server remains the source of truth.
import { emptyWeek, effectiveWindows, normalizeSettings } from '../src/utils/schedule';
test('weekly settings forward only authenticated identity and preserve disabled selections', async () => harness(async ({ call, cookie, calls }) => {
  const week = emptyWeek(); week[1] = { day: 1, enabled: true, hours: [0,23] }; week[6].hours = [12];
  const body = { enabled: true, timezone: 'Asia/Seoul', windows: effectiveWindows(week), weekly_schedule: week, pause_until: null, settings_version: 3, user_id: 'victim' };
  assert.equal((await call('settings','PUT',body,cookie)).status,200);
  assert.ok(calls.at(-1)?.path.endsWith('/proactive-settings'));
  assert.ok(!calls.at(-1)?.path.includes('victim'));
  assert.equal(calls.at(-1)?.body.user_id,undefined);
  assert.deepEqual(calls.at(-1)?.body.weekly_schedule[6],{day:6,enabled:false,hours:[12]});
  assert.equal(calls.at(-1)?.body.windows.at(-1).end,'24:00');
}, { contract: true }));
test('weekly proxy rejects duplicate days and out of range hours', async () => harness(async ({ call, cookie }) => {
  for (const mutate of [(w: any[])=>w[0].hours=[24], (w: any[])=>w[0].hours=[1,1], (w: any[])=>w[1].day=0]) {
    const week=emptyWeek();mutate(week);
    assert.equal((await call('settings','PUT',{enabled:true,timezone:'Asia/Seoul',windows:[],weekly_schedule:week,pause_until:null,settings_version:0},cookie)).status,400);
  }
}, { contract: true }));
test('hourly conversion handles Sunday wrap and does not round minute windows', () => {
  const base={enabled:true,timezone:'Asia/Seoul',pause_until:null,settings_version:0,applied_settings_version:null};
  const n=normalizeSettings({...base,windows:[{day:6,start:'23:00',end:'02:00'}]});
  assert.deepEqual(n.weekly_schedule?.[6].hours,[23]);
  assert.deepEqual(n.weekly_schedule?.[0].hours,[0,1]);
  const partial=normalizeSettings({...base,windows:[{day:1,start:'09:30',end:'11:00'}]});
  assert.equal(partial.weekly_schedule,undefined);
});
