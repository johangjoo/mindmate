import test from 'node:test';
import assert from 'node:assert/strict';
import { media, type MediaCall } from './media';

const voice = 'a'.repeat(32), avatar = 'b'.repeat(32), handle = 'c'.repeat(48);
const key = '12345678-1234-4123-8123-123456789abc';
const headers = () => new Headers();
function spy(value: any = { result: true }) {
  const calls: unknown[][] = [];
  const call: MediaCall = async (...args) => { calls.push(args); return typeof value === 'function' ? value() : value; };
  return { call, calls };
}
function png(width = 768, height = 768) {
  const data = new Uint8Array(24);
  data.set([137, 80, 78, 71, 13, 10, 26, 10]);
  data.set([73, 72, 68, 82], 12);
  const view = new DataView(data.buffer);
  view.setUint32(16, width); view.setUint32(20, height);
  return data;
}
function wav() {
  const data = new Uint8Array(46);
  data.set([82, 73, 70, 70]); data.set([87, 65, 86, 69], 8);
  new DataView(data.buffer).setUint32(4, data.length - 8, true);
  return data;
}
function audio(data = wav(), extra: Record<string, string> = {}) {
  return new Response(data, { headers: {
    'Content-Type': 'audio/wav', 'X-Voice-ID': voice, 'X-Voice-Revision': '3',
    'X-TTS-Model': 'qwen-1.7b', ...extra,
  } });
}

test('account-scoped library, preference and avatar JSON reads retain data shape', async () => {
  for (const path of ['voices', 'voices/preferences', `voices/${voice}`, 'avatars', 'avatars/current', `avatars/${avatar}`]) {
    const value = { voices: [], avatars: [], selection: null, version: 2, selection_version: 4 };
    const { call, calls } = spy(value);
    assert.equal(await media(path, 'GET', undefined, headers(), call), value);
    assert.deepEqual(calls, [['/' + path, 'GET']]);
  }
});

test('audio upload forwards only raw bytes and normalized name/content type', async () => {
  const { call, calls } = spy();
  const data = new Uint8Array([1, 2, 3]).buffer;
  await media('voices?name=%20%EB%82%B4%20%EB%AA%A9%EC%86%8C%EB%A6%AC%20', 'POST', data,
    new Headers({ 'Content-Type': 'application/octet-stream', 'X-API-Key': 'do-not-forward', 'X-Mindmate-Preview-Session': 'do-not-forward' }), call);
  assert.deepEqual(calls, [['/voices?name=' + encodeURIComponent('내 목소리'), 'POST', data,
    { 'Content-Type': 'application/octet-stream' }]]);
});

test('avatar upload preserves idempotency key across caller retries', async () => {
  const { call, calls } = spy();
  const data = png().buffer;
  const incoming = new Headers({ 'Content-Type': 'image/png', 'Idempotency-Key': key, 'Authorization': 'never-forward' });
  await media('avatars?name=Demo%20robot', 'POST', data, incoming, call);
  await media('avatars?name=Demo%20robot', 'POST', data, incoming, call);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[0], ['/avatars?name=Demo%20robot', 'POST', data,
    { 'Content-Type': 'image/png', 'Idempotency-Key': key }]);
  assert.deepEqual(calls[0], calls[1]);
});

test('all supported image upload types reach the same fixed route', async () => {
  for (const type of ['image/jpeg', 'image/png', 'image/webp']) {
    const { call, calls } = spy();
    await media('avatars?name=x', 'POST', new ArrayBuffer(1), new Headers({ 'Content-Type': type, 'Idempotency-Key': key }), call);
    assert.deepEqual(calls[0][3], { 'Content-Type': type, 'Idempotency-Key': key });
  }
});

test('invalid uploads are rejected before any upstream request', async () => {
  const cases: [string, unknown, Record<string, string>][] = [
    ['voices?name=x', new ArrayBuffer(0), { 'Content-Type': 'application/octet-stream' }],
    ['voices?name=x', new Uint8Array(2), { 'Content-Type': 'application/octet-stream' }],
    ['voices?name=x', { file: 'fake' }, { 'Content-Type': 'application/octet-stream' }],
    ['voices?name=x', new ArrayBuffer(1), { 'Content-Type': 'audio/wav' }],
    ['voices?name=x', new ArrayBuffer(1), { 'Content-Type': 'application/octet-stream', 'Content-Encoding': 'gzip' }],
    ['voices?name=', new ArrayBuffer(1), { 'Content-Type': 'application/octet-stream' }],
    ['voices?name=' + 'x'.repeat(81), new ArrayBuffer(1), { 'Content-Type': 'application/octet-stream' }],
    ['avatars?name=x', new ArrayBuffer(1), { 'Content-Type': 'image/png' }],
    ['avatars?name=x', new ArrayBuffer(1), { 'Content-Type': 'image/png', 'Idempotency-Key': '../key' }],
    ['avatars?name=x', new ArrayBuffer(1), { 'Content-Type': 'image/heic', 'Idempotency-Key': key }],
  ];
  for (const [path, body, incoming] of cases) {
    const { call, calls } = spy();
    await assert.rejects(media(path, 'POST', body, new Headers(incoming), call), /확인/);
    assert.equal(calls.length, 0);
  }
});

test('both raw upload routes enforce their ten MiB limit', async () => {
  for (const name of ['voices', 'avatars']) {
    const { call, calls } = spy();
    await assert.rejects(media(name + '?name=x', 'POST', new ArrayBuffer(10 * 1024 * 1024 + 1),
      new Headers({ 'Content-Type': name === 'voices' ? 'application/octet-stream' : 'image/png', 'Idempotency-Key': key }), call), /10/);
    assert.equal(calls.length, 0);
  }
});

test('voice preference realtime, personal and clear use versioned PUTs', async () => {
  const preferences = [null, { mode: 'realtime', voice: 'marin' },
    { mode: 'custom', voice_id: voice, revision: 3, tts_model: 'qwen-1.7b' },
    { mode: 'custom', voice_id: voice, revision: 3, tts_model: 'qwen-0.6b' }];
  for (const preference of preferences) {
    const { call, calls } = spy();
    await media('voices/preferences', 'PUT', { expected_version: 2, preference, ignored: 'discard' }, headers(), call);
    assert.deepEqual(calls, [['/voices/preferences', 'PUT', { expected_version: 2, preference }, { 'Content-Type': 'application/json' }]]);
  }
});

test('malformed preference versions, models and IDs never reach server', async () => {
  const values = [undefined, [], {}, { expected_version: -1, preference: null },
    { expected_version: true, preference: null }, { expected_version: 2 },
    { expected_version: 2, preference: { mode: 'realtime', voice: 'https://other' } },
    { expected_version: 2, preference: { mode: 'custom', voice_id: voice, revision: 0, tts_model: 'qwen-1.7b' } },
    { expected_version: 2, preference: { mode: 'custom', voice_id: voice, revision: 1, tts_model: 'unknown' } },
    { expected_version: 2, preference: { mode: 'custom', voice_id: '../other', revision: 1, tts_model: 'qwen-1.7b' } }];
  for (const value of values) {
    const { call, calls } = spy();
    await assert.rejects(media('voices/preferences', 'PUT', value, headers(), call), /확인/);
    assert.equal(calls.length, 0);
  }
});

test('deprecated voice selection cannot bypass the versioned preference route', async () => {
  const { call, calls } = spy();
  await assert.rejects(media('voices/selection', 'PUT', { voice_id: voice }, headers(), call), /새로고침/);
  assert.equal(calls.length, 0);
});

test('voice edit and deletion always require unselected server check', async () => {
  const { call, calls } = spy();
  await media(`voices/${voice}`, 'PATCH', { transcript: '  원문 그대로  ', ignored: true }, headers(), call);
  await media(`voices/${voice}`, 'DELETE', { confirm: true }, headers(), call);
  assert.deepEqual(calls, [
    [`/voices/${voice}?require_unselected=true`, 'PATCH', { transcript: '원문 그대로' }, { 'Content-Type': 'application/json' }],
    [`/voices/${voice}?require_unselected=true`, 'DELETE'],
  ]);
  await assert.rejects(media(`voices/${voice}`, 'DELETE', {}, headers(), call), /확인/);
  await assert.rejects(media(`voices/${voice}`, 'PATCH', { transcript: 'x'.repeat(2001) }, headers(), call), /확인/);
  assert.equal(calls.length, 2);
});

test('avatar selection preserves optimistic version and supports default avatar', async () => {
  for (const avatar_id of [avatar, null]) {
    const { call, calls } = spy();
    const body = { avatar_id, selection_version: 5 };
    await media('avatars/selection', 'PUT', body, headers(), call);
    assert.deepEqual(calls, [['/avatars/selection', 'PUT', body, { 'Content-Type': 'application/json' }]]);
  }
});

test('avatar deletion forwards neither a filesystem path nor client response body', async () => {
  const { call, calls } = spy();
  await media(`avatars/${avatar}`, 'DELETE', undefined, headers(), call);
  assert.deepEqual(calls, [[`/avatars/${avatar}`, 'DELETE']]);
  await assert.rejects(media('avatars/selection', 'PUT', { avatar_id: avatar, selection_version: -1 }, headers(), call), /확인/);
});

test('personal preview prepares once and returns a local URL with millisecond expiry', async () => {
  const expires = Date.now() + 120_000;
  const { call, calls } = spy({ handle, expires_at: expires, remote_url: 'https://untrusted.invalid' });
  assert.deepEqual(await media(`voices/${voice}/preview?revision=3`, 'POST', undefined, headers(), call),
    { url: '/api/v1/voices/previews/' + handle, expires_at: expires });
  assert.deepEqual(calls, [[`/inference/tts/voices/${voice}/preview?revision=3`, 'POST']]);
});

test('preview rejects malformed, missing and extra revisions or nonempty body', async () => {
  for (const suffix of ['', '?revision=0', '?revision=01', '?revision=-1', '?revision=NaN',
    '?revision=9007199254740992', '?revision=1&revision=2', '?revision=1&other=x']) {
    const { call, calls } = spy();
    await assert.rejects(media(`voices/${voice}/preview${suffix}`, 'POST', undefined, headers(), call), /확인/);
    assert.equal(calls.length, 0);
  }
  const { call, calls } = spy();
  await assert.rejects(media(`voices/${voice}/preview?revision=1`, 'POST', { text: 'override' }, headers(), call), /확인/);
  assert.equal(calls.length, 0);
});

test('preview rejects unknown handles, expired results and upstream URLs', async () => {
  for (const value of [null, {}, { handle: 'https://other', expires_at: Date.now() + 120_000 },
    { handle, expires_at: 0 }, { handle, expires_at: 'future' }]) {
    const { call } = spy(value);
    await assert.rejects(media(`voices/${voice}/preview?revision=3`, 'POST', undefined, headers(), call), /미리 듣기/);
  }
});

test('private preview fetch validates WAV/model metadata and keeps only safe response headers', async () => {
  const { call, calls } = spy(() => audio(wav(), { 'X-Secret': 'never-forward' }));
  const result = await media(`voices/previews/${handle}`, 'GET', undefined, headers(), call) as Response;
  assert.deepEqual(calls, [[`/inference/tts/voices/previews/${handle}`, 'GET', undefined, { Accept: 'audio/wav' }, true]]);
  assert.equal(result.headers.get('Content-Type'), 'audio/wav');
  assert.equal(result.headers.get('Cache-Control'), 'private, no-store');
  assert.equal(result.headers.get('X-Secret'), null);
  assert.deepEqual(new Uint8Array(await result.arrayBuffer()), wav());
});

test('WAV range and HEAD requests reuse existing clip without another synthesis', async () => {
  for (const [range, expected] of [['bytes=0-9', 'bytes 0-9/46'], ['bytes=40-', 'bytes 40-45/46'], ['bytes=-4', 'bytes 42-45/46']]) {
    const { call, calls } = spy(() => audio());
    const result = await media(`voices/previews/${handle}`, 'GET', undefined, new Headers({ Range: range }), call) as Response;
    assert.equal(result.status, 206);
    assert.equal(result.headers.get('Content-Range'), expected);
    assert.equal(calls[0][1], 'GET');
    assert.equal(calls.length, 1);
  }
  const { call } = spy(() => audio());
  const head = await media(`voices/previews/${handle}`, 'HEAD', undefined, headers(), call) as Response;
  assert.equal(head.headers.get('Content-Length'), '46');
  assert.equal((await head.arrayBuffer()).byteLength, 0);
});

test('invalid or multiple WAV ranges return 416', async () => {
  for (const range of ['bytes=100-', 'bytes=20-10', 'bytes=0-1,3-4', 'bytes=-0', 'bytes=-', 'wrong']) {
    const { call } = spy(() => audio());
    const result = await media(`voices/previews/${handle}`, 'GET', undefined, new Headers({ Range: range }), call) as Response;
    assert.equal(result.status, 416);
    assert.equal(result.headers.get('Content-Range'), 'bytes */46');
  }
});

test('wrong WAV model, voice ID, revision, MIME and RIFF body all fail closed', async () => {
  const wrongRiff = wav(); wrongRiff[0] = 0;
  const wrongLength = wav(); wrongLength[4] = 0;
  const responses = [() => audio(wav(), { 'X-TTS-Model': 'other' }), () => audio(wav(), { 'X-Voice-ID': 'other' }),
    () => audio(wav(), { 'X-Voice-Revision': '0' }), () => audio(wav(), { 'Content-Type': 'text/plain' }),
    () => audio(wrongRiff), () => audio(wrongLength), () => audio(new Uint8Array(20)),
    () => audio(wav(), { 'Content-Length': '2' })];
  for (const value of responses) {
    const { call } = spy(value);
    await assert.rejects(media(`voices/previews/${handle}`, 'GET', undefined, headers(), call), /미리 듣기/);
  }
});

test('avatar assets use only fixed id/frame path, not query values or supplied URLs', async () => {
  for (const frame of ['idle', 'talk_1', 'talk_2']) {
    const { call, calls } = spy(() => new Response(png(), { headers: { 'Content-Type': 'image/png' } }));
    const result = await media(`avatars/${avatar}/assets/${frame}.png?revision=2`, 'GET', undefined, headers(), call) as Response;
    assert.deepEqual(calls, [[`/avatars/${avatar}/assets/${frame}.png`, 'GET', undefined, { Accept: 'image/png' }, true]]);
    assert.equal(result.headers.get('Content-Type'), 'image/png');
    assert.equal(result.headers.get('Cache-Control'), 'private, no-store');
    assert.deepEqual(new Uint8Array(await result.arrayBuffer()), png());
  }
});

test('wrong PNG MIME, dimensions and magic never reach image renderer', async () => {
  const invalid = png(); invalid[0] = 0;
  const responses = [() => new Response(png(512), { headers: { 'Content-Type': 'image/png' } }),
    () => new Response(png(), { headers: { 'Content-Type': 'image/jpeg' } }),
    () => new Response(invalid, { headers: { 'Content-Type': 'image/png' } }),
    () => new Response(new Uint8Array(4), { headers: { 'Content-Type': 'image/png' } }),
    () => new Response(png(), { status: 206, headers: { 'Content-Type': 'image/png' } })];
  for (const value of responses) {
    const { call } = spy(value);
    await assert.rejects(media(`avatars/${avatar}/assets/idle.png`, 'GET', undefined, headers(), call), /캐릭터/);
  }
});

test('asset and WAV streaming limits apply even without Content-Length', async () => {
  for (const [path, type, size] of [[`avatars/${avatar}/assets/idle.png`, 'image/png', 10 * 1024 * 1024],
    [`voices/previews/${handle}`, 'audio/wav', 2 * 1024 * 1024]] as const) {
    let cancelled = false;
    const stream = new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new Uint8Array(size + 1)); },
      cancel() { cancelled = true; },
    });
    const { call } = spy(new Response(stream, { headers: { 'Content-Type': type,
      'X-Voice-ID': voice, 'X-Voice-Revision': '1', 'X-TTS-Model': 'qwen-1.7b' } }));
    await assert.rejects(media(path, 'GET', undefined, headers(), call), /읽을 수 없습니다/);
    assert.equal(cancelled, true);
  }
});

test('unrecognized paths, methods, account injection and query overrides never call upstream', async () => {
  for (const path of ['https://evil.invalid/avatars', '//evil.invalid/voices', '/voices', 'voices/../avatars',
    'avatars/%2e%2e/users/other', 'avatars\\other', 'avatars#fragment', 'voices?name=%ZZ',
    'voices?user_id=other', 'avatars/current?url=https://other', 'avatars?name=a&name=b',
    `voices/${voice}?require_unselected=false`, `avatars/${avatar}/assets/unknown.png`,
    `avatars/${avatar}/assets/idle.png?revision=1&url=evil`, `voices/previews/${handle}0`]) {
    const { call, calls } = spy();
    await assert.rejects(media(path, 'GET', undefined, headers(), call), /확인|지원하지/);
    assert.equal(calls.length, 0);
  }
  const { call, calls } = spy();
  await assert.rejects(media('voices', 'get', undefined, headers(), call), /확인/);
  await assert.rejects(media('avatars', 'TRACE', undefined, headers(), call), /지원하지/);
  assert.equal(calls.length, 0);
});

test('failed avatar creation is never retried automatically', async () => {
  let calls = 0;
  const call: MediaCall = async () => { calls++; throw new Error('서버 응답 확인 실패'); };
  await assert.rejects(media('avatars?name=x', 'POST', png().buffer,
    new Headers({ 'Content-Type': 'image/png', 'Idempotency-Key': key }), call), /서버 응답/);
  assert.equal(calls, 1);
});
