import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { applicationKey } from '../src/push-browser';

const source = readFileSync(new URL('../public/mindmate-push-sw.js', import.meta.url), 'utf8');
function worker(windows: any[] = []) {
  const handlers: Record<string, (event: any) => void> = {};
  const notices: any[] = [], opened: string[] = [];
  const self = {
    addEventListener: (name: string, fn: any) => { handlers[name] = fn; },
    skipWaiting() {}, location: { origin: 'https://mobile.example' },
    registration: { showNotification: async (title: string, options: any) => { notices.push({ title, ...options }); } },
    clients: { claim: async () => {}, matchAll: async () => windows, openWindow: async (url: string) => { opened.push(url); } },
  };
  vm.runInNewContext(source, { self, URL });
  async function fire(name: string, data: any) {
    let pending: Promise<any> | undefined;
    handlers[name]({ ...data, waitUntil: (value: Promise<any>) => { pending = value; } });
    await pending;
  }
  return { handlers, notices, opened, fire };
}
test('push worker ignores private content and URLs, has no cache/fetch interception', async () => {
  const w = worker();
  assert.equal(w.handlers.fetch, undefined);
  await w.fire('push', { data: { json: () => ({ notice_id: 'opaque-1', title: 'private', body: 'private', url: 'https://evil.example' }) } });
  assert.equal(w.notices[0].body, '확인할 일정이 있습니다.');
  assert.equal(w.notices[0].tag, 'mindmate-opaque-1');
  assert.equal(w.notices[0].renotify, false);
  assert.ok(!JSON.stringify(w.notices).includes('private'));
  await w.fire('notificationclick', { notification: { close() {}, data: { url: 'https://evil.example' } } });
  assert.deepEqual(w.opened, ['/#tasks']);
});
test('push handles malformed payload with generic notice and focuses only own origin', async () => {
  const received: unknown[] = []; let focused = 0;
  const w = worker([{ url: 'https://evil.example', focus() { throw new Error('wrong origin'); } },
    { url: 'https://mobile.example/', postMessage: (data: unknown) => received.push(data), focus: async () => { focused++; } }]);
  await w.fire('push', { data: { json() { throw new Error('invalid JSON'); } } });
  assert.equal(w.notices[0].tag, 'mindmate-pending');
  await w.fire('notificationclick', { notification: { close() {} } });
  assert.equal(focused, 1); assert.equal((received[0] as any).type, 'mindmate:open-tasks');
  assert.deepEqual(w.opened, []);
});
test('VAPID public key accepts only an uncompressed P-256 key', () => {
  const bytes = Buffer.alloc(65, 1); bytes[0] = 4;
  assert.equal(applicationKey(bytes.toString('base64url')).length, 65);
  assert.throws(() => applicationKey('invalid'));
  bytes[0] = 3;
  assert.throws(() => applicationKey(bytes.toString('base64url')));
});
