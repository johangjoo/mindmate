import { test, expect, type Page } from '@playwright/test';

const last = { pending_count: 0, last_processed_at: '2026-12-01T09:20:30+09:00',
  last_result: { created: 1, updated: 0, cancelled: 1, completed: 0, duplicates: 0, stale: 0 } };
async function fixture(page: Page, state: { task?: typeof last | null; taskError?: boolean; memoryError?: boolean; enabled?: boolean; pending?: number }) {
  const calls: { path: string; method: string }[] = [];
  await page.route('**/api/v1/**', async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice('/api/v1/'.length);
    calls.push({ path, method: req.method() });
    if ((path === 'task-processing' && state.taskError) || (path === 'memory-pending' && state.memoryError))
      return route.fulfill({ status: 502, json: { success: false, message: '서버 연결 실패' } });
    let data: unknown = [];
    if (path === 'auth') data = { authenticated: true, defaultAvailable: false };
    if (path === 'profile') data = { userId: 'fixture', userName: '시험 계정', robotName: '시험 로봇' };
    if (path === 'capabilities') data = { schemaAvailable: true, facts: true, tasks: true, memoryPending: true, taskProcessing: state.enabled !== false };
    if (path === 'memory-pending') data = { pending_count: 3, batch_size: 5 };
    if (path === 'task-processing') data = state.task === null
      ? { pending_count: state.pending ?? 0, last_processed_at: null, last_result: null } : state.task ?? last;
    await route.fulfill({ json: { success: true, data } });
  });
  return calls;
}

test('schedule result and P5 progress are separate and polling never writes', async ({ page }) => {
  const state = { task: last };
  const calls = await fixture(page, state);
  await page.clock.install();
  await page.goto('/');
  await expect(page.getByLabel('일반 기억 정리 상태')).toContainText('기억 정리 대기 3/5');
  const card = page.getByRole('region', { name: '일정 처리 상태' });
  await expect(card).toContainText('마지막 처리');
  await expect(card).toContainText('추가 1 · 수정 0 · 취소 1 · 완료 0');
  const before = calls.filter(call => call.path === 'task-processing').length;
  state.task = { ...last, pending_count: 2 };
  await page.clock.fastForward(15001);
  await expect(card).toContainText('대기 2회');
  expect(calls.filter(call => call.path === 'task-processing').length).toBeGreaterThan(before);
  await page.getByRole('button', { name: '할 일', exact: true }).click();
  await expect(card).toContainText('대기 2회');
  state.task = { ...last, pending_count: 0, last_result: { ...last.last_result, created: 0, cancelled: 0 } };
  await page.getByRole('button', { name: '할 일 새로고침' }).click();
  await expect(card).toContainText('일정 변경 없음');
  expect(calls.every(call => call.method === 'GET' && !call.path.includes('flush'))).toBe(true);
  await expect(page.locator('body')).toHaveJSProperty('scrollWidth', await page.locator('body').evaluate(e => e.clientWidth));
});

test('memory query failure does not hide the completed schedule result', async ({ page }) => {
  await fixture(page, { memoryError: true });
  await page.goto('/');
  await expect(page.getByRole('alert')).toContainText('정리 대기 조회 실패');
  await expect(page.getByRole('region', { name: '일정 처리 상태' })).toContainText('추가 1 · 수정 0 · 취소 1 · 완료 0');
});

test('schedule query failure hides outdated result while memory progress stays visible and recovers', async ({ page }) => {
  const state = { taskError: false };
  const calls = await fixture(page, state);
  await page.goto('/');
  const card = page.getByRole('region', { name: '일정 처리 상태' });
  await expect(card).toContainText('마지막 처리');
  state.taskError = true;
  await page.getByRole('button', { name: '기억 새로고침' }).click();
  await expect(card.getByRole('alert')).toContainText('일정 처리 조회 실패');
  await expect(card).not.toContainText('추가 1');
  await expect(page.getByLabel('일반 기억 정리 상태')).toContainText('기억 정리 대기 3/5');
  state.taskError = false;
  await page.getByRole('button', { name: '기억 새로고침' }).click();
  await expect(card).toContainText('추가 1');
  expect(calls.every(call => call.method === 'GET')).toBe(true);
});

test('zero pending without a processing record is not labelled saved or completed', async ({ page }) => {
  const state = { task: null, pending: 0 };
  await fixture(page, state);
  await page.goto('/');
  const card = page.getByRole('region', { name: '일정 처리 상태' });
  await expect(card).toContainText('처리 기록 없음');
  await expect(card).toContainText('대기 없음');
  await expect(card).not.toContainText('완료');
  state.pending = 7;
  await page.getByRole('button', { name: '기억 새로고침' }).click();
  await expect(card).toContainText('대기 7회');
});

test('old servers without the schedule capability keep P5 and never query the new route', async ({ page }) => {
  const calls = await fixture(page, { enabled: false });
  await page.goto('/');
  await expect(page.getByLabel('일반 기억 정리 상태')).toContainText('기억 정리 대기 3/5');
  await expect(page.getByRole('region', { name: '일정 처리 상태' })).toHaveCount(0);
  expect(calls.some(call => call.path === 'task-processing')).toBe(false);
});
