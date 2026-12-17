import { test, expect, type Page } from '@playwright/test';
import type { Task } from '../../src/mobile-types';
import { taskPage } from './task-fixtures';

const current = new Date('2026-12-01T03:00:00Z');
const task = (id: number, values: Partial<Task> = {}): Task => ({ task_id: id, title: 'Fixture ' + id,
  due_date: '2026-12-02', due_time: null, scheduled_at: null, time_precision: 'date',
  timezone: 'Asia/Seoul', status: 'pending', needs_clarification: false, revision: 4, ...values });
async function fixture(page: Page, state: { rows: Task[]; failure?: number; now?: Date; readFailure?: { bucket: string; offset: number }; buckets?: { upcoming: Task[]; overdue: Task[] } }) {
  const writes: { method: string; body: any }[] = [];
  await page.clock.install({ time: current });
  await page.route('**/api/v1/**', async route => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.slice('/api/v1/'.length);
    let data: unknown = [];
    if (path === 'auth') data = { authenticated: true, defaultAvailable: false };
    if (path === 'profile') data = { userId: 'fixture', userName: '시험 계정', robotName: '시험 로봇' };
    if (path === 'capabilities') data = { schemaAvailable: true, facts: true, tasks: true, taskEdit: true, taskDelete: true };
    if (path === 'tasks') {
      if (state.readFailure && url.searchParams.get('bucket') === state.readFailure.bucket && Number(url.searchParams.get('offset')) === state.readFailure.offset)
        return route.fulfill({ status: 502, json: { success: false, message: '목록 조회 실패' } });
      data = state.buckets && url.searchParams.has('bucket')
        ? state.buckets[url.searchParams.get('bucket') === 'pending_overdue' ? 'overdue' : 'upcoming']
        : taskPage(url, state.rows, state.now ?? current);
    }
    if (/^tasks\/\d+$/.test(path)) {
      const body = req.postDataJSON();
      writes.push({ method: req.method(), body });
      if (state.failure) return route.fulfill({ status: state.failure,
        json: { success: false, message: state.failure === 409 ? '다른 곳에서 내용이 변경되었습니다.' : '서버 응답을 확인하지 못했습니다.' } });
      const id = Number(path.split('/')[1]);
      const original = state.rows.find(t => t.task_id === id)!;
      expect(body.revision).toBe(original.revision);
      if (req.method() === 'DELETE') {
        expect(body.confirm).toBe(true);
        state.rows = state.rows.filter(t => t.task_id !== id);
        data = { deleted: true };
      } else {
        data = { ...original, ...body, scheduled_at: null, revision: original.revision! + 1 };
        state.rows = state.rows.map(t => t.task_id === id ? data as Task : t);
      }
    }
    await route.fulfill({ json: { success: true, data } });
  });
  await page.goto('/');
  await page.getByRole('button', { name: '할 일', exact: true }).click();
  return writes;
}

test('upcoming and overdue tasks offer edit, postpone and delete', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  const state = { rows: [task(1, { title: '먼 일정', due_date: '2026-12-20' }),
    task(2, { title: '기한 지난 일정', due_date: '2026-11-30' }), task(3, { title: '임박 일정' })] };
  const writes = await fixture(page, state);
  const upcoming = page.getByRole('region', { name: '예정된 할 일' });
  const overdue = page.getByRole('region', { name: '기한 지난 할 일' });
  await expect(upcoming.locator('article h3')).toHaveText(['임박 일정', '먼 일정']);
  await expect(overdue.locator('article h3')).toHaveText(['기한 지난 일정']);
  expect(await upcoming.evaluate((element) => element.compareDocumentPosition(document.querySelector('[aria-label="기한 지난 할 일"]')!) & Node.DOCUMENT_POSITION_FOLLOWING)).toBeTruthy();
  for (const name of ['연기', '수정', '삭제']) await expect(overdue.getByRole('button', { name, exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect(page.getByRole('button', { name: '완료', exact: true })).toHaveCount(0);
  expect(writes).toEqual([]);
});

test('editing an overdue task keeps it pending and offers no completion action', async ({ page }) => {
  const state = { rows: [task(1, { title: '반납할 책', due_date: '2026-11-30' })] };
  const writes = await fixture(page, state);
  const card = page.getByRole('region', { name: '기한 지난 할 일' });
  await card.getByRole('button', { name: '수정', exact: true }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('combobox')).toHaveCount(0);
  await dialog.getByLabel('할 일', { exact: true }).fill('도서관 책 반납');
  await dialog.getByRole('button', { name: '저장', exact: true }).click();
  await expect(card.getByRole('heading', { name: '도서관 책 반납' })).toBeVisible();
  expect(writes).toHaveLength(1);
  expect(state.rows[0].status).toBe('pending');
});

test('date-only overdue rescheduling keeps its draft on failure and never creates midnight', async ({ page }) => {
  const state = { rows: [task(1, { title: '연기할 일정', due_date: '2026-11-30' })], failure: 502 };
  const writes = await fixture(page, state);
  await page.getByRole('region', { name: '기한 지난 할 일' }).getByRole('button', { name: '연기', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '할 일 연기' });
  await expect(dialog.getByRole('button', { name: '저장', exact: true })).toBeDisabled();
  await expect(dialog.getByLabel('시간 (선택)')).toHaveValue('');
  await dialog.getByLabel('날짜', { exact: true }).fill('2026-12-03');
  await dialog.getByRole('button', { name: '저장', exact: true }).click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await expect(dialog.getByLabel('날짜', { exact: true })).toHaveValue('2026-12-03');
  expect(state.rows[0].due_date).toBe('2026-11-30');
  state.failure = 0;
  await dialog.getByRole('button', { name: '저장', exact: true }).click();
  await expect(page.getByRole('region', { name: '예정된 할 일' })).toContainText('연기할 일정');
  await expect(page.getByRole('region', { name: '기한 지난 할 일' })).toHaveCount(0);
  expect(writes.at(-1)?.body).toMatchObject({ due_date: '2026-12-03', due_time: null, status: 'pending', revision: 4 });
});

test('overdue delete supports cancel and retry without pretending the task vanished', async ({ page }) => {
  const state = { rows: [task(1, { title: '삭제할 지난 일정', due_date: '2026-11-30' })], failure: 502 };
  const writes = await fixture(page, state);
  const card = page.getByRole('region', { name: '기한 지난 할 일' });
  await card.getByRole('button', { name: '삭제', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '할 일 삭제' });
  await dialog.getByRole('button', { name: '취소', exact: true }).click();
  expect(writes).toEqual([]);
  await card.getByRole('button', { name: '삭제', exact: true }).click();
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  expect(state.rows).toHaveLength(1);
  state.failure = 0;
  await dialog.getByRole('button', { name: '삭제', exact: true }).click();
  await expect(page.getByText('할 일이 없습니다.', { exact: true })).toBeVisible();
  expect(writes.at(-1)).toEqual({ method: 'DELETE', body: { confirm: true, revision: 4 } });
});

test('crossing the deadline moves a task into the overdue section instead of hiding it', async ({ page }) => {
  const state = { rows: [task(1, { title: '경계 일정', due_date: '2026-12-01', due_time: '12:00:05',
    time_precision: 'minute' as const, scheduled_at: '2026-12-01T03:00:05Z' })], now: current };
  await fixture(page, state);
  await expect(page.getByRole('region', { name: '예정된 할 일' })).toContainText('경계 일정');
  state.now = new Date('2026-12-01T03:00:05Z');
  await page.clock.fastForward(5001);
  await expect(page.getByRole('region', { name: '기한 지난 할 일' })).toContainText('경계 일정');
  await expect(page.getByText('할 일이 없습니다.', { exact: true })).toHaveCount(0);
});

test('management respects server buckets when the client clock disagrees', async ({ page }) => {
  await fixture(page, { rows: [], buckets: { upcoming: [task(1, { title: '서버 예정', due_date: '2026-11-30' })],
    overdue: [task(2, { title: '서버 기한 지남', due_date: '2026-12-20' })] } });
  await expect(page.getByRole('region', { name: '예정된 할 일' })).toContainText('서버 예정');
  await expect(page.getByRole('region', { name: '기한 지난 할 일' })).toContainText('서버 기한 지남');
});

test('bucket pagination is independent, retries failed pages and resets both after deletion', async ({ page }) => {
  const rows = Array.from({ length: 101 }, (_, index) => task(index + 1, { title: `예정 ${index + 1}` }));
  rows.push(...Array.from({ length: 101 }, (_, index) => task(index + 201, { title: `지난 ${index + 1}`, due_date: '2026-11-30' })));
  const state: Parameters<typeof fixture>[1] = { rows };
  const reads: { bucket: string | null; offset: number }[] = [];
  page.on('request', request => { const url = new URL(request.url());
    if (url.pathname === '/api/v1/tasks' && url.searchParams.has('bucket'))
      reads.push({ bucket: url.searchParams.get('bucket'), offset: Number(url.searchParams.get('offset')) });
  });
  await fixture(page, state);
  const upcoming = page.getByRole('region', { name: '예정된 할 일' });
  const overdue = page.getByRole('region', { name: '기한 지난 할 일' });
  await expect(upcoming.locator('article')).toHaveCount(100);
  await expect(overdue.locator('article')).toHaveCount(100);
  expect(reads.every(read => read.offset === 0)).toBe(true);
  state.readFailure = { bucket: 'pending_overdue', offset: 100 };
  await overdue.getByRole('button', { name: '지난 할 일 더 보기' }).click();
  await expect(overdue.getByRole('alert')).toContainText('목록 조회 실패');
  await expect(upcoming.getByRole('alert')).toHaveCount(0);
  await expect(overdue.locator('article')).toHaveCount(100);
  state.readFailure = undefined;
  await overdue.getByRole('button', { name: '지난 할 일 더 보기' }).click();
  await expect(overdue.locator('article')).toHaveCount(101);
  await expect(overdue.getByRole('button', { name: '지난 할 일 더 보기' })).toHaveCount(0);
  await upcoming.getByRole('button', { name: '예정 더 보기' }).click();
  await expect(upcoming.locator('article')).toHaveCount(101);
  const beforeRefresh = reads.length;
  await page.clock.fastForward(5001);
  await expect.poll(() => reads.length).toBeGreaterThanOrEqual(beforeRefresh + 4);
  expect(reads.slice(beforeRefresh).every(read => read.offset <= 100)).toBe(true);
  const beforeDelete = reads.length;
  await upcoming.locator('article').first().getByRole('button', { name: '삭제', exact: true }).click();
  await page.getByRole('dialog', { name: '할 일 삭제' }).getByRole('button', { name: '삭제', exact: true }).click();
  await expect(upcoming.locator('article')).toHaveCount(100);
  await expect(overdue.locator('article')).toHaveCount(100);
  expect(reads.slice(beforeDelete).filter(read => read.offset === 0).map(read => read.bucket)).toEqual(expect.arrayContaining(['pending_upcoming', 'pending_overdue']));
});

test('one failed bucket leaves the other usable without showing an empty overall list', async ({ page }) => {
  const state: Parameters<typeof fixture>[1] = { rows: [task(1)], readFailure: { bucket: 'pending_overdue', offset: 0 } };
  await fixture(page, state);
  await expect(page.getByRole('region', { name: '예정된 할 일' }).locator('article')).toHaveCount(1);
  const overdue = page.getByRole('region', { name: '기한 지난 할 일' });
  await expect(overdue.getByRole('alert')).toContainText('목록 조회 실패');
  await expect(page.getByText('할 일이 없습니다.', { exact: true })).toHaveCount(0);
  state.readFailure = undefined;
  await overdue.getByRole('button', { name: '다시 시도', exact: true }).click();
  await expect(overdue).toHaveCount(0);
});
