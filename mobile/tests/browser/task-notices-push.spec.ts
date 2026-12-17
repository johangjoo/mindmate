import { test, expect, type Page } from '@playwright/test';

const pub = Buffer.concat([Buffer.from([4]), Buffer.alloc(64, 1)]).toString('base64url');
const auth = Buffer.alloc(16, 2).toString('base64url');
const id = 'a'.repeat(32);
async function fixture(page: Page, options: { deny?: boolean; notices?: boolean; subscribed?: boolean; enabled?: boolean; expiredDefault?: boolean; cleanupFails?: boolean } = {}) {
  const writes: string[] = [];
  let current = 'fixture', loggedIn = !options.expiredDefault, subscribed = !!options.subscribed;
  let seen: string | null = null, dismissed: string | null = null;
  const now = new Date().toISOString();
  await page.addInitScript(({ pub, auth, subscribed, deny, cleanupFails }) => {
    const state = { subscribed, permissions: 0, unsubscribed: 0, registered: subscribed, deny };
    (window as any).__pushMock = state;
    const subscription = { endpoint: 'https://push.example.test/subscription', toJSON: () => ({ endpoint: 'https://push.example.test/subscription', keys: { p256dh: pub, auth } }), unsubscribe: async () => { state.unsubscribed++; if (cleanupFails) throw new Error('fixture unavailable'); state.subscribed = false; return true; } };
    const registration = { active: { scriptURL: location.origin + '/mindmate-push-sw.js' }, pushManager: { getSubscription: async () => state.subscribed ? subscription : null,
      subscribe: async () => { state.subscribed = true; return subscription; } } };
    class NotificationMock { static permission = 'default'; static async requestPermission() { state.permissions++; NotificationMock.permission = deny ? 'denied' : 'granted'; return NotificationMock.permission; } }
    Object.defineProperty(window, 'Notification', { value: NotificationMock, configurable: true });
    Object.defineProperty(window, 'PushManager', { value: class {}, configurable: true });
    const events = new EventTarget();
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: {
      getRegistration: async () => state.registered ? registration : null,
      register: async () => { state.registered = true; return registration; },
      addEventListener: events.addEventListener.bind(events), removeEventListener: events.removeEventListener.bind(events),
      dispatchEvent: events.dispatchEvent.bind(events),
    } });
  }, { pub, auth, subscribed: !!options.subscribed, deny: !!options.deny, cleanupFails: !!options.cleanupFails });
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/', ''), method = route.request().method();
    let data: any = [], status = 200;
    if (method !== 'GET') writes.push(path);
    if (path === 'auth') data = { authenticated: loggedIn, defaultAvailable: !!options.expiredDefault };
    else if (path === 'auth/default') { loggedIn = true; current = 'default'; data = {}; }
    else if (path === 'auth/logout') { loggedIn = false; data = null; }
    else if (path === 'auth/login') { current = route.request().postDataJSON().userId; loggedIn = true; data = {}; }
    else if (!loggedIn) status = 401;
    else if (path === 'profile') data = { userId: current, userName: current, robotName: 'fixture' };
    else if (path === 'capabilities') data = { schemaAvailable: true, facts: true, sessions: true, tasks: true, webPush: true, taskNotices: !!options.notices };
    else if (path === 'push/config') data = { enabled: options.enabled !== false, public_key: pub };
    else if (path === 'push/status') data = { subscribed };
    else if (path === 'push/subscriptions') { if (method === 'DELETE' && options.cleanupFails) status = 502; else { subscribed = method === 'POST'; data = { subscribed }; } }
    else if (path === 'task-notices') data = { server_time: now, unseen_count: seen ? 0 : 1, items: [{ notice_id: id, task_id: 1, task_version: 'b'.repeat(64), title: '시험 일정', due_date: '2099-12-01', due_time: null, timezone: 'Asia/Seoul', kind: 'last_chance', created_at: now, send_before_at: '2099-12-02T00:00:00Z', expires_at: '2099-12-09T00:00:00Z', seen_at: seen, dismissed_at: dismissed }] };
    else if (path === 'task-notices/' + id + '/seen') { seen = now; data = { notice_id: id, seen_at: seen, dismissed_at: dismissed }; }
    else if (path === 'task-notices/' + id + '/dismiss') { dismissed = now; data = { notice_id: id, seen_at: seen, dismissed_at: dismissed }; }
    await route.fulfill({ status, json: { success: status === 200, data, message: status === 401 ? '계정 연결 만료' : undefined } });
  });
  return { writes };
}
async function settings(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: '설정', exact: true }).click();
  return page.getByRole('article', { name: '휴대폰 푸시 알림', exact: true });
}
test('push permission is requested only by the button and logout removes the old subscription', async ({ page }, info) => {
  const { writes } = await fixture(page); const card = await settings(page);
  await expect(card.getByText('이 기기 알림 꺼짐', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => (window as any).__pushMock.permissions)).toBe(0);
  expect(writes.filter(p => p === 'push/subscriptions')).toEqual([]);
  await card.getByRole('button', { name: '이 기기 알림 켜기', exact: true }).click();
  await expect(card.getByText('이 기기 알림 연결됨', { exact: true })).toBeVisible();
  await card.screenshot({ path: 'artifacts/t113-push-' + info.project.name + '.png' });
  expect(await page.evaluate(() => (window as any).__pushMock.permissions)).toBe(1);
  await page.getByRole('button', { name: '계정 연결 해제', exact: true }).click();
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toBeVisible();
  expect(await page.evaluate(() => (window as any).__pushMock.unsubscribed)).toBe(1);
  expect(writes.slice(-2)).toEqual(['push/subscriptions', 'auth/logout']);
});
test('denied permission never creates a server subscription', async ({ page }) => {
  const { writes } = await fixture(page, { deny: true }); const card = await settings(page);
  await card.getByRole('button', { name: '이 기기 알림 켜기', exact: true }).click();
  await expect(card.getByText('브라우저에서 알림 차단됨', { exact: true })).toBeVisible();
  expect(writes).not.toContain('push/subscriptions');
});
test('account switch cleans up the prior subscription and never enables the new account automatically', async ({ page }) => {
  const { writes } = await fixture(page, { subscribed: true }); await settings(page);
  await page.getByRole('button', { name: '계정 변경', exact: true }).click();
  await page.getByLabel('변경할 사용자 ID').fill('second');
  await page.getByLabel('변경할 API 키').fill('mk_fixture_second');
  await page.getByRole('button', { name: '이 계정 적용', exact: true }).click();
  await expect(page.getByRole('article', { name: '휴대폰 푸시 알림', exact: true }).getByText('이 기기 알림 꺼짐', { exact: true })).toBeVisible();
  expect(writes.indexOf('push/subscriptions')).toBeLessThan(writes.indexOf('auth/login'));
  expect(await page.evaluate(() => (window as any).__pushMock.permissions)).toBe(0);
  expect(await page.evaluate(() => (window as any).__pushMock.unsubscribed)).toBe(1);
});
test('expired account detaches locally without creating a new subscription', async ({ page }) => {
  const { writes } = await fixture(page, { subscribed: true }); await settings(page);
  await page.evaluate(() => window.dispatchEvent(new Event('mindmate:auth-expired')));
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toBeVisible();
  await expect.poll(() => page.evaluate(() => (window as any).__pushMock.unsubscribed)).toBe(1);
  expect(writes).not.toContain('push/subscriptions');
});
test('expired cookie at startup detaches before default-account auto login', async ({ page }) => {
  const { writes } = await fixture(page, { subscribed: true, expiredDefault: true }); await settings(page);
  expect(await page.evaluate(() => (window as any).__pushMock.unsubscribed)).toBe(1);
  expect(await page.evaluate(() => (window as any).__pushMock.permissions)).toBe(0);
  expect(writes).toContain('auth/default');
  expect(writes).not.toContain('push/subscriptions');
});
test('push cleanup failures do not prevent clearing the signed-in account', async ({ page }) => {
  const { writes } = await fixture(page, { subscribed: true, cleanupFails: true }); await settings(page);
  await page.getByRole('button', { name: '계정 연결 해제', exact: true }).click();
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toBeVisible();
  await expect(page.getByText('계정 연결 해제 · 기기 알림 해제 여부 확인 필요', { exact: true })).toBeVisible();
  expect(writes.slice(-2)).toEqual(['push/subscriptions', 'auth/logout']);
});
test('push links open tasks, including old links, without fetching an in-app notice feed', async ({ page }) => {
  const { writes } = await fixture(page, { notices: true });
  const feeds: string[] = [];
  page.on('request', req => {
    if (/\/api\/v1\/(deliveries|task-notices)(?:[/?]|$)/.test(req.url())) feeds.push(req.url());
  });
  for (const fragment of ['tasks', 'notifications']) {
    await page.goto('/?entry=' + fragment + '#' + fragment);
    await expect(page.getByRole('heading', { name: '할 일', exact: true })).toBeVisible();
    await expect(page.getByRole('navigation').getByRole('button')).toHaveText(['기억', '할 일', '로봇 관리', '설정']);
  }
  for (const type of ['mindmate:open-tasks', 'mindmate:open-notifications']) {
    await page.getByRole('button', { name: '기억', exact: true }).click();
    await page.evaluate(type => navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: { type } })), type);
    await expect(page.getByRole('heading', { name: '할 일', exact: true })).toBeVisible();
  }
  await expect(page.getByRole('article', { name: '모바일 일정 알림', exact: true })).toHaveCount(0);
  expect(feeds).toEqual([]);
  expect(writes).toEqual([]);
});
