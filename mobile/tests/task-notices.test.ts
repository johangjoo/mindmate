import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { AddressInfo } from 'node:net';
import express, { type NextFunction, type Request, type Response } from 'express';
import { normalizeTaskNotices, normalizeTaskNoticeReceipt, registerTaskNoticeRoutes } from '../api/task-notices';

const notice = { notice_id: 'a'.repeat(32), task_id: 12, task_version: 'b'.repeat(64), title: '  시험 일정  ',
  due_date: '2026-12-01', due_time: '20:00:00', timezone: 'Asia/Seoul', kind: 'last_chance',
  created_at: '2026-12-01T19:55:00.123456+09:00', send_before_at: '2026-12-01T20:00:00+09:00',
  expires_at: '2026-12-08T20:00:00+09:00', seen_at: null, dismissed_at: null };
const serverTime = '2026-12-01T10:56:00Z';
const feed = { items: [notice], server_time: serverTime };
const seen = { notice_id: notice.notice_id, seen_at: serverTime, dismissed_at: null };

test('task notices normalize the bounded feed, preserve title text, and remove private metadata', () => {
  assert.deepEqual(normalizeTaskNotices({ ...feed, private: 'secret', unseen_count: 1,
    items: [{ ...notice, user_id: 'other', api_key: 'private', source_quote: 'private' }] }), {
    items: [notice], server_time: serverTime, unseen_count: 1,
  });
  assert.deepEqual(normalizeTaskNotices({ items: [], server_time: serverTime }), { items: [], server_time: serverTime, unseen_count: 0 });
  assert.equal(normalizeTaskNotices({ ...feed, items: [{ ...notice, due_date: '2028-02-29', due_time: null, timezone: 'UTC' }] })?.items[0].due_time, null);
  assert.equal(normalizeTaskNotices({ ...feed, items: [{ ...notice, seen_at: serverTime }], unseen_count: 0 })?.unseen_count, 0);
  assert.equal(normalizeTaskNotices({ ...feed, items: [{ ...notice, dismissed_at: serverTime }] })?.unseen_count, 0);
});

test('task notices reject malformed feed shape, count, timestamp, and duplicate identity', () => {
  for (const value of [null, [], {}, { ...feed, items: {} }, { ...feed, items: [null] },
    { ...feed, server_time: '2026-12-01' }, { ...feed, server_time: '2026-12-01T10:56:00' },
    { ...feed, server_time: '2026-02-30T00:00:00Z' }, { ...feed, server_time: '2026-12-01T24:00:00Z' },
    { ...feed, server_time: '2026-12-01T10:56:00+09:99' },
    { ...feed, unseen_count: -1 }, { ...feed, unseen_count: 1.5 }, { ...feed, unseen_count: '1' },
    { ...feed, unseen_count: true }, { ...feed, unseen_count: 0 },
    { ...feed, items: Array.from({ length: 101 }, (_, i) => ({ ...notice, notice_id: i.toString(16).padStart(32, '0') })) },
    { ...feed, items: [notice, notice] }]) assert.equal(normalizeTaskNotices(value), null);
});

test('task notices reject malformed item fields instead of dropping individual items', () => {
  const invalid: Record<string, unknown>[] = [
    { notice_id: '../other' }, { notice_id: 'a'.repeat(33) }, { notice_id: 12 },
    { task_id: '12' }, { task_id: 0 }, { task_id: -1 }, { task_id: 1.5 }, { task_id: true }, { task_id: Number.MAX_SAFE_INTEGER + 1 },
    { task_version: 'b'.repeat(63) }, { task_version: null }, { title: '' }, { title: '  ' }, { title: 'a'.repeat(2001) },
    { due_date: '2026-02-29' }, { due_date: '2026-02-30' }, { due_date: null },
    { due_time: '24:00' }, { due_time: '12:60' }, { due_time: '12:00:99' }, { due_time: 1200 }, { due_time: undefined },
    { timezone: 'Invalid/Place' }, { timezone: '+09:00' }, { timezone: 'A'.repeat(65) }, { timezone: undefined },
    { kind: 'followup' }, { created_at: '2026-12-01' }, { created_at: '2026-12-01T12:00:00' },
    { send_before_at: null }, { expires_at: 'wrong' }, { seen_at: false }, { seen_at: undefined },
    { dismissed_at: '2026-12-01T23:61:00Z' },
  ];
  for (const patch of invalid) assert.equal(normalizeTaskNotices({ ...feed, items: [{ ...notice, ...patch }] }), null, JSON.stringify(patch));
});

test('receipt normalization exposes no task completion or account metadata', () => {
  assert.deepEqual(normalizeTaskNoticeReceipt({ ...seen, completed: true, task_id: 12, user_id: 'other' }), seen);
  for (const value of [null, [], {}, { ...seen, notice_id: 'wrong' }, { ...seen, seen_at: undefined },
    { ...seen, dismissed_at: true }, { ...seen, seen_at: '2026-12-01' }]) assert.equal(normalizeTaskNoticeReceipt(value), null);
});

class TestError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}
type Call = { userId: string; apiKey: string; path: string; method: string; body: unknown };
type Options = { available?: boolean; data?: unknown; receipt?: unknown; failure?: number };
async function harness(run: (h: {
  call: (path?: string, method?: string, cookie?: string, body?: unknown) => Promise<globalThis.Response>;
  calls: Call[]; caps: string[];
}) => Promise<void>, options: Options = {}) {
  const app = express();
  app.use(express.json());
  app.use((req, res, next) => {
    res.set('Cache-Control', 'no-store');
    const userId = /^session=(a|b)$/.exec(req.get('cookie') ?? '')?.[1];
    if (!userId) { res.status(401).json({ success: false }); return; }
    res.locals.session = { userId, apiKey: 'fixture-' + userId, expires: Date.now() + 60000 };
    next();
  });
  const calls: Call[] = [], caps: string[] = [];
  registerTaskNoticeRoutes(app, {
    route: fn => (req, res, next) => { void fn(req, res).catch(next); },
    remote: async (s, path, method = 'GET', body) => {
      calls.push({ userId: s.userId, apiKey: s.apiKey, path, method, body });
      if (options.failure) throw new TestError(options.failure, 'UPSTREAM_ERROR');
      return method === 'GET' ? options.data === undefined ? feed : options.data :
        options.receipt === undefined ? path.endsWith('/seen') ? seen : { ...seen, seen_at: null, dismissed_at: serverTime } : options.receipt;
    },
    userPath: s => '/users/' + encodeURIComponent(s.userId),
    requireCapability: async key => { caps.push(key); if (options.available === false) throw new TestError(501, 'NOT_SUPPORTED'); },
    invalid: () => new TestError(400, 'INVALID_INPUT'),
    ok: (res, data) => res.json({ success: true, data }),
  });
  app.use((_req, res) => { res.status(404).json({ success: false }); });
  app.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if ((error as { type?: string })?.type === 'entity.parse.failed') {
      res.status(400).json({ success: false, code: 'INVALID_INPUT' }); return;
    }
    const known = error instanceof TestError;
    res.status(known ? error.status : 500).json({ success: false, code: known ? error.code : 'INTERNAL_ERROR' });
  });
  const server = app.listen(0, '127.0.0.1');
  await new Promise<void>(resolve => server.once('listening', resolve));
  const base = 'http://127.0.0.1:' + (server.address() as AddressInfo).port + '/api/v1/task-notices';
  try {
    await run({ calls, caps, call: (path = '', method = 'GET', cookie = 'session=a', body) => fetch(base + path, {
      method, headers: { Cookie: cookie, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    }) });
  } finally { await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve())); }
}

test('list requires authentication and uses only cookie identity without automatic writes', async () => harness(async ({ call, calls, caps }) => {
  assert.equal((await call('', 'GET', '')).status, 401);
  assert.equal(calls.length, 0);
  for (const cookie of ['session=a', 'session=b']) {
    const response = await call('?userId=other&session_id=ignored', 'GET', cookie);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('cache-control'), 'no-store');
    assert.deepEqual((await response.json()).data, { ...feed, unseen_count: 1 });
  }
  assert.deepEqual(calls, ['a', 'b'].map(userId => ({ userId, apiKey: 'fixture-' + userId,
    path: '/users/' + userId + '/task-notices', method: 'GET', body: undefined })));
  assert.deepEqual(caps, ['taskNotices', 'taskNotices']);
  for (const method of ['POST', 'PUT', 'PATCH', 'DELETE']) assert.equal((await call('', method)).status, 404);
  assert.equal(calls.length, 2);
}));

test('seen and dismiss are separate explicit receipts with no task mutation or forwarded identity', async () => harness(async ({ call, calls }) => {
  for (const action of ['seen', 'dismiss']) {
    assert.equal((await call('/' + notice.notice_id + '/' + action, 'POST', '')).status, 401);
    const response = await call('/' + notice.notice_id + '/' + action + '?userId=b', 'POST');
    assert.equal(response.status, 200);
    const receipt = (await response.json()).data;
    assert.equal(receipt.notice_id, notice.notice_id);
    assert.equal(receipt[action === 'seen' ? 'seen_at' : 'dismissed_at'], serverTime);
    assert.deepEqual(calls.at(-1), { userId: 'a', apiKey: 'fixture-a',
      path: '/users/a/task-notices/' + notice.notice_id + '/' + action, method: 'POST', body: undefined });
    for (const method of ['GET', 'PUT', 'PATCH', 'DELETE']) assert.equal((await call('/' + notice.notice_id + '/' + action, method)).status, 404);
  }
  assert.equal(calls.length, 2);
}));

test('unsupported capability blocks every upstream notice call', async () => harness(async ({ call, calls }) => {
  for (const [path, method] of [['', 'GET'], ['/' + notice.notice_id + '/seen', 'POST'], ['/' + notice.notice_id + '/dismiss', 'POST']]) {
    assert.equal((await call(path, method)).status, 501);
  }
  assert.equal(calls.length, 0);
}, { available: false }));

test('receipt IDs and unexpected body values cannot inject upstream paths or task changes', async () => harness(async ({ call, calls }) => {
  for (const id of ['wrong', 'a'.repeat(33), encodeURIComponent('../other'), encodeURIComponent('a?userId=b'), encodeURIComponent('a/seen')]) {
    assert.equal((await call('/' + id + '/seen', 'POST')).status, 400);
  }
  for (const body of [{ userId: 'b' }, { completed: true }, { task_version: notice.task_version }, [], 'wrong']) {
    assert.equal((await call('/' + notice.notice_id + '/dismiss', 'POST', 'session=a', body)).status, 400);
  }
  assert.equal(calls.length, 0);
}));

test('malformed upstream pages return 502 and never mark any notice as seen', async () => harness(async ({ call, calls }) => {
  const response = await call();
  assert.equal(response.status, 502);
  assert.deepEqual(await response.json(), { success: false, code: 'INVALID_RESPONSE',
    message: '일정 알림 상태를 확인하지 못했습니다. 다시 조회해 주세요.' });
  assert.equal(calls.length, 1); assert.equal(calls[0].method, 'GET');
}, { data: { ...feed, items: [{ ...notice, seen_at: false }], secret: 'private' } }));

test('receipt response must match the requested notice and confirm the requested action', async () => {
  for (const receipt of [null, { ...seen, notice_id: 'c'.repeat(32) }, { ...seen, seen_at: null }, { ...seen, seen_at: 'wrong' }]) {
    await harness(async ({ call, calls }) => {
      const response = await call('/' + notice.notice_id + '/seen', 'POST');
      assert.equal(response.status, 502); assert.equal(calls.length, 1);
    }, { receipt });
  }
  await harness(async ({ call }) => {
    assert.equal((await call('/' + notice.notice_id + '/dismiss', 'POST')).status, 502);
  }, { receipt: seen });
});

test('stale 409 is preserved without automatic retry or a false receipt', async () => harness(async ({ call, calls }) => {
  const response = await call('/' + notice.notice_id + '/seen', 'POST');
  assert.equal(response.status, 409);
  assert.deepEqual(await response.json(), { success: false, code: 'UPSTREAM_ERROR' });
  assert.equal(calls.length, 1);
}, { failure: 409 }));
