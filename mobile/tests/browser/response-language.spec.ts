import { expect, test, type Page } from '@playwright/test';

async function open(page: Page, available = true, withAvatar = false) {
  const server = { value: 'ko', version: 0, reads: 0, badAck: false, user: 'a' };
  const writes: object[] = [];
  await page.clock.install();
  await page.route('**/api/v1/**', async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice('/api/v1/'.length);
    let data: unknown = [];
    if (path === 'auth') data = { authenticated: true, defaultAvailable: false };
    if (path === 'profile') data = { userId: server.user, userName: '시험 계정', robotName: null };
    if (path === 'capabilities') data = { schemaAvailable: true, responseLanguage: available, avatars: withAvatar, device: withAvatar };
    if (path === 'response-language') {
      if (req.headers()['x-mindmate-account'] !== server.user)
        return route.fulfill({ status: 409, json: { success: false, code: 'ACCOUNT_CHANGED', message: '연결 계정이 변경되었습니다.' } });
      if (req.method() === 'PUT') {
        const body = req.postDataJSON();
        writes.push(body);
        if (server.badAck) return route.fulfill({ json: { success:true, data: { response_language: 'ja', version: 0 } } });
        if (body.expected_version !== server.version)
          return route.fulfill({ status: 409, json: { success:false, code:'UPSTREAM_ERROR', message:'버전 충돌' } });
        server.value = body.response_language;
        server.version++;
      } else server.reads++;
      data = { response_language: server.value, version: server.version };
    }
    await route.fulfill({ json: { success: true, data } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: '로봇 관리', exact:true }).click();
  const picker = page.getByRole('combobox', { name: '답변 언어' });
  if (available) await expect(picker).toHaveValue('ko');
  return { server, writes, picker, save: page.getByRole('button', {name:'답변 언어 저장'}) };
}

test('five account languages, explicit save and compact layout', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 700 });
  const { server, writes, picker, save } = await open(page);
  await expect(picker.locator('option')).toHaveText(['한국어','일본어','영어','중국어','자동 (사용자 언어)']);
  await expect(save).toBeDisabled();
  await picker.selectOption('ja');
  expect(writes).toEqual([]);
  await save.click();
  await expect(page.getByText('저장된 언어 · 일본어')).toBeVisible();
  expect(writes).toEqual([{ response_language: 'ja', expected_version: 0 }]);
  await expect(save).toBeDisabled();
  await picker.selectOption('auto');
  await save.click();
  await expect(page.getByText('저장된 언어 · 자동')).toBeVisible();
  expect(server.version).toBe(2);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test('Pi changes sync on timer and refocus without losing an unsubmitted choice', async ({ page }) => {
  const { server, writes, picker } = await open(page);
  server.value = 'en'; server.version++;
  await page.clock.fastForward(11000);
  await expect(picker).toHaveValue('en');
  await picker.selectOption('zh');
  server.value = 'ja'; server.version++;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page.getByText('저장된 언어 · 일본어')).toBeVisible();
  await expect(picker).toHaveValue('zh');
  await page.getByRole('button', { name: '저장된 언어 사용' }).click();
  await expect(picker).toHaveValue('ja');
  expect(writes).toEqual([]);
  await page.getByRole('button', { name:'기억', exact:true }).click();
  const before = server.reads;
  await page.clock.fastForward(21000);
  expect(server.reads).toBe(before);
});

test('write conflict keeps draft and reloads once, overwrite requires another click', async ({ page }) => {
  const { server, writes, picker, save } = await open(page);
  await picker.selectOption('ja');
  server.value = 'zh'; server.version++;
  await save.click();
  await expect(page.getByText('저장된 언어 · 중국어')).toBeVisible();
  await expect(page.getByText(/다른 기기에서 변경됨/)).toBeVisible();
  await expect(picker).toHaveValue('ja');
  expect(writes).toEqual([{ response_language:'ja', expected_version:0 }]);
  await save.click();
  await expect(page.getByText('저장된 언어 · 일본어')).toBeVisible();
  expect(writes[1]).toEqual({ response_language:'ja', expected_version:1 });
});

test('bad acknowledgement and cross-tab account switch never claim success', async ({ page }) => {
  const { server, writes, picker, save } = await open(page);
  server.badAck = true;
  await picker.selectOption('ja');
  await save.click();
  await expect(page.getByText('답변 언어를 확인하지 못했습니다.')).toBeVisible();
  await expect(save).toBeDisabled();
  server.user = 'b';
  await page.clock.fastForward(11000);
  await expect(page.getByText('연결 계정이 변경되었습니다.')).toBeVisible();
  await expect(page.getByText('저장된 언어 · 한국어')).toBeVisible();
  await expect(save).toBeDisabled();
  expect(writes.length).toBe(1);
});

test('old API has no controls or language requests', async ({ page }) => {
  const { server, picker } = await open(page, false);
  await expect(page.getByRole('heading', { name: '내 로봇' })).toBeVisible();
  await expect(picker).toHaveCount(0);
  await page.clock.fastForward(11000);
  expect(server.reads).toBe(0);
});

test('language and avatar stay unique during device refresh with a draft', async ({ page }) => {
  const { writes, picker, save } = await open(page, true, true);
  const heading = page.getByRole('heading', { name: '답변 언어', exact: true });
  const avatar = page.getByText('캐릭터', { exact: true });
  await expect(heading).toHaveCount(1);
  await picker.selectOption('ja');
  for (let i = 0; i < 4; i++) {
    const device = page.waitForResponse(r => r.url().endsWith('/api/v1/device'));
    await page.clock.fastForward(31000);
    await device;
    await expect(heading).toHaveCount(1);
    await expect(avatar).toHaveCount(1);
    await expect(picker).toHaveValue('ja');
    await expect(save).toBeEnabled();
  }
  expect(writes).toEqual([]);
});
