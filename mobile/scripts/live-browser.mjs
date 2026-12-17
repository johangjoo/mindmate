import { chromium } from '@playwright/test';
import assert from 'node:assert/strict';
process.loadEnvFile('.env.local');
const userId = process.env.MOBILE_TEST_USER_ID, apiKey = process.env.MOBILE_TEST_API_KEY;
if (!userId || !apiKey) throw new Error('Missing local test credentials');
let stage = 'launch', browser;
try {
  browser = await chromium.launch({ channel: 'chrome' });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', () => errors.push('pageerror'));
  // This live check cannot mutate production data.
  await page.route('**/api/v1/**', route => {
    const req = route.request(), p = new URL(req.url()).pathname;
    if (req.method() !== 'GET' && !p.endsWith('/auth/login') && !p.endsWith('/auth/logout') && !p.endsWith('/auth/default')) return route.abort();
    return route.continue();
  });
  await page.goto('http://127.0.0.1:' + (process.env.PORT || '3107'));
  stage = 'login';
  if (process.env.MINDMATE_PROTOTYPE_AUTOLOGIN !== 'true') {
  await page.getByLabel('사용자 ID', { exact: true }).fill(userId);
  await page.getByLabel('API 키', { exact: true }).fill(apiKey);
  await page.getByRole('button', { name: '계정 연결', exact: true }).click();
  }
  stage = 'facts';
  await page.getByRole('button', { name: /^전체/ }).click();
  await page.locator('.memory-card, .card.empty').first().waitFor({ timeout: 30000 });
  const facts = await page.locator('.memory-card').count();
  if (facts) {
    stage = 'memory editor';
    await page.locator('.memory-card').first().getByRole('button', { name: '수정', exact: true }).click();
    await page.getByRole('dialog', { name: '기억 수정' }).waitFor();
    assert.ok((await page.getByLabel('내용', { exact: true }).inputValue()).length > 0);
    await page.getByRole('dialog').getByRole('button', { name: '취소', exact: true }).click();
  }
  const caps = (await (await page.request.get(new URL('/api/v1/capabilities', page.url()).href)).json()).data;
  if (caps.memoryPending) await page.getByText(/^(?:기억 )?정리 대기 \d+\/\d+$/).waitFor();
  stage = 'sessions';
  await page.getByRole('button', { name: '대화 원문', exact: true }).click();
  await page.locator('summary, .card.empty').first().waitFor({ timeout: 30000 });
  const sessions = await page.locator('summary').count();
  if (sessions) {
    await page.locator('summary').first().click();
    assert.ok(await page.locator('.transcript li').count() > 0);
  }
  stage = 'tasks';
  await page.getByRole('button', { name: '할 일', exact: true }).click();
  await page.locator('article, .card.empty').first().waitFor({ timeout: 30000 });
  const tasks = await page.locator('article').count();
  assert.deepEqual(await page.getByRole('navigation').getByRole('button').allTextContents(), ['기억', '할 일', '설정']);
  stage = 'settings';
  await page.getByRole('button', { name: '설정', exact: true }).click();
  assert.equal(caps.factEdit, true); assert.equal(caps.taskEdit, true); assert.equal(caps.taskDelete, true);
  if (caps.settings) await page.getByRole('button', { name: '저장된 설정 불러오기' }).waitFor();
  else await page.getByText('설정 연결 준비 중', { exact: true }).waitFor();
  if (caps.settings && caps.exhibitionReminders) {
    await page.getByLabel('선제개입 빈도').waitFor();
    const inventory = (await (await page.request.get(new URL('/api/v1/exhibition/reminders',page.url()).href)).json()).data;
    if (inventory.enabled) await page.getByRole('button',{name:'알람 초기화', exact:true}).waitFor();
  }
  if (caps.profileEdit) {
    await page.getByRole('button',{name:'프로필 수정', exact:true}).click();
    await page.getByLabel('사용자 호칭').waitFor();
    await page.getByLabel('로봇 이름').waitFor();
    await page.getByLabel('답변 말투').waitFor();
    await page.getByRole('dialog').getByRole('button',{name:'취소'}).click();
  }
  if (caps.voiceSettings && caps.voices) {
    const cards = page.locator('.app-main article');
    await cards.nth(0).getByText('사용자 ID', {exact:true}).waitFor();
    await cards.nth(1).getByText('목소리 선택', {exact:true}).waitFor();
    await cards.nth(2).getByText('목소리 등록·관리', {exact:true}).waitFor();
    await page.getByText('목소리 선택',{exact:true}).click();
    await page.getByRole('button',{name:'기본 목소리',exact:true}).click();
    await page.getByRole('radio',{name:'Marin',exact:true}).waitFor();
    assert.equal(await page.getByRole('radiogroup',{name:'Realtime 목소리'}).getByRole('radio').count(),10);
    assert.equal(await page.getByRole('button',{name:'목소리 설정 저장',exact:true}).isDisabled(),true);
  }
  if (caps.voices) {
    await page.getByText('목소리 등록·관리',{exact:true}).click();
    await page.getByRole('button',{name:'목소리 등록',exact:true}).waitFor();
  }
  let usage = null;
  if (caps.usage) {
    const result = await page.request.get('http://127.0.0.1:' + (process.env.PORT || '3107') + '/api/v1/usage');
    assert.equal(result.status(), 200);
    const data = (await result.json()).data;
    assert.ok(Array.isArray(data.items));
    usage = data.items.length;
    await page.getByRole('heading', { name: '대화 사용시간', exact: true }).waitFor();
    if (!usage) await page.getByText('사용 기록이 없습니다.', { exact: true }).waitFor();
    else await page.locator('.usage-entry').first().waitFor();
  }
  if (process.env.MINDMATE_PROTOTYPE_AUTOLOGIN === 'true') {
    assert.equal(await page.getByRole('button', { name: '계정 변경', exact: true }).isVisible(), true);
    await page.getByRole('button', { name: '기본 테스트 계정으로 돌아가기' }).click();
    await page.getByRole('button', { name: '계정 변경', exact: true }).waitFor();
  }
  assert.equal(await page.evaluate(() => localStorage.getItem('mindmate_active_user')), null);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.deepEqual(errors, []);
  stage = 'logout';
  await page.getByRole('button', { name: '계정 연결 해제' }).click();
  await page.getByRole('heading', { name: '계정 연결', exact: true }).waitFor();
  console.log(JSON.stringify({ liveBrowser: 'passed', counts: { facts, sessions, tasks, usage }, viewport: '390x844', productionMutations: 0, privateScreenshots: 0 }));
} catch {
  console.error(JSON.stringify({ liveBrowser: 'failed', stage }));
  process.exitCode = 1;
} finally { await browser?.close(); }
