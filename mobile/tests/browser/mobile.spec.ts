import { test, expect, type Page } from '@playwright/test';
import { taskPage } from './task-fixtures';

test('a task removed by the robot disappears on refresh without a mobile receipt', async ({ page }) => {
  await fixture(page, { companion: true, prototype: true });
  await page.clock.install({ time: new Date('2026-12-01T03:00:00Z') });
  const oldRequests: string[] = [];
  page.on('request', req => {
    if (/\/api\/v1\/(deliveries|task-notices)(?:[/?]|$)/.test(req.url())) oldRequests.push(req.method());
  });
  const row = { task_id: 9, title: '도서관 책 반납', due_date: '2026-12-02', due_time: null,
    scheduled_at: null, timezone: 'Asia/Seoul', status: 'pending' };
  let rows = [row];
  await page.route(/\/api\/v1\/tasks(?:\?.*)?$/, route =>
    route.fulfill({ json: { success: true, data: taskPage(new URL(route.request().url()), rows, new Date('2026-12-01T03:00:00Z')) } }));
  await page.goto('/#tasks');
  await expect(page.getByRole('heading', { name: row.title })).toBeVisible();
  rows = [];
  await page.clock.fastForward(5100);
  await expect(page.getByText('할 일이 없습니다.', { exact: true })).toBeVisible();
  expect(oldRequests).toEqual([]);
});
const caps = { schemaAvailable: true, facts: true, sessions: true, factEdit: true, factDelete: true, tasks: true, taskEdit: false, device: false, pair: false, settings: false, deliveries: false, extract: true };
async function fixture(page: Page, options: { failedDelete?: boolean; companion?: boolean; failedLogin?: boolean; delayFacts?: boolean; prototype?: boolean; settingsFailure?: number } = {}) {
  let authenticated = false;
  let currentUser = 'fixture';
  let failDelete = options.failedDelete ?? false;
  let factCount = 1;
  let settings = { enabled: true, timezone: 'Asia/Seoul', windows: [{ day: 1, start: '22:00', end: '02:00' }], pause_until: null, settings_version: 2, applied_settings_version: 1 };
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1/', '');
    const method = route.request().method();
    let data: any = null; let status = 200; let message = '';
    if (path === 'auth') data = { authenticated, defaultAvailable: !!options.prototype };
    else if (path === 'auth/default') { authenticated = true; currentUser = 'fixture'; data = {}; }
    else if (path === 'auth/login') {
      if (route.request().postDataJSON()?.apiKey === 'bad-key') { status = 401; message = 'API 키를 확인해 주세요.'; }
      else if (options.failedLogin) { status = 502; message = '서버에 연결할 수 없습니다.'; } else { authenticated = true; currentUser = route.request().postDataJSON().userId; data = {}; }
    } else if (path === 'auth/logout') { authenticated = false; }
    else if (!authenticated) { status = 401; message = '계정을 연결해 주세요.'; }
    else if (path === 'profile') data = { userId: currentUser, userName: currentUser === 'fixture' ? '테스트 사용자' : '두 번째 사용자', robotName: '메이트' };
    else if (path === 'capabilities') data = options.companion ? { ...caps, device: true, pair: true, settings: true, deliveries: true, taskEdit: true, taskDelete: true } : caps;
    else if (path === 'facts') {
      if (options.delayFacts) await new Promise(r => setTimeout(r, 300));
      data = factCount ? [{ memory_id: 1, content: '시험용 기억입니다. 실제 사용자 데이터가 아닙니다.', created_at: '2026-11-10T02:00:00Z', domain_tags: ['시험'], scope: 'shared' }] : [];
    } else if (path === 'facts/1' && method === 'DELETE') {
      if (failDelete) { status = 502; message = '삭제 요청에 실패했습니다.'; } else { factCount = 0; data = { deleted: true }; }
    } else if (path === 'facts/1' && method === 'PATCH') data = { updated: true };
    else if (path === 'sessions') data = [{ session_id: 'session1', session_date: '2026-11-10', transcript: [{ role: 'user', text: '시험용 대화 원문' }] }];
    else if (path === 'tasks') data = taskPage(new URL(route.request().url()), [
      { task_id: 1, title: '날짜만 있는 시험 일정', due_date: '2099-11-10', due_time: null, timezone: 'Asia/Seoul', scheduled_at: null, time_precision: 'date', status: 'pending', revision: 1 },
      { task_id: 2, title: '지난 시험 일정', due_date: '2001-11-10', due_time: null, timezone: 'Asia/Seoul', scheduled_at: null, time_precision: 'date', status: 'pending', revision: 1 },
    ]);
    else if (path === 'tasks/1' && method === 'PATCH') data = route.request().postDataJSON();
    else if (path === 'device') data = { device_id: 'test-device', name: '시험 로봇', online: false, last_seen_at: '2026-11-10T01:00:00Z', applied_settings_version: 1, revision: 1 };
    else if (path === 'settings') {
      if (method === 'PUT') { if (options.settingsFailure) { status=options.settingsFailure; message='다른 곳에서 내용이 변경되었습니다. 새로고침 후 다시 시도해 주세요.'; } else settings = { ...route.request().postDataJSON(), settings_version: 3, applied_settings_version: 1 }; }
      data = settings;
    }
    else if (path === 'deliveries') data = [{ delivery_id: '1', task_id: 1, title: '시험 알림', status: 'interrupted', occurred_at: '2026-11-10T01:00:00Z', reason: 'STOP' }];
    else { status = 404; message = '지원하지 않는 요청'; }
    await route.fulfill({ status, json: { success: status === 200, data, message } });
  });
  return { allowDelete: () => { failDelete = false; }, expire: () => { authenticated = false; } };
}
async function login(page: Page) {
  await page.goto('/');
  await page.getByLabel('사용자 ID', { exact: true }).fill('fixture');
  await page.getByLabel('API 키', { exact: true }).fill('mk_fixture_not_a_real_key');
  await page.getByRole('button', { name: '계정 연결', exact: true }).click();
  await page.getByRole('button', { name: /^전체/ }).click();
}
test('login, mobile navigation, date-only and unsupported states', async ({ page }) => {
  const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  await fixture(page); await login(page);
  await expect(page.getByText('시험용 기억입니다. 실제 사용자 데이터가 아닙니다.')).toBeVisible();
  await page.getByRole('button', { name: '대화 원문', exact: true }).click();
  await page.getByText('대화 원문 보기').click();
  await expect(page.getByText('시험용 대화 원문')).toBeVisible();
  await page.getByRole('button', { name: '할 일', exact: true }).click();
  await expect(page.getByText('2099-11-10')).toBeVisible();
  await expect(page.getByRole('region', { name: '기한 지난 할 일' })).toContainText('지난 시험 일정');
  await expect(page.getByRole('button', { name: '조회된 전체' })).toHaveCount(0);
  await expect(page.getByText('예정·미정')).toHaveCount(0);
  await expect(page.getByRole('navigation').getByRole('button')).toHaveText(['기억', '할 일', '로봇 관리', '설정']);
  await page.getByRole('button', { name: '로봇 관리', exact: true }).click();
  await expect(page.getByText('설정 연결 준비 중', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/robot-' + test.info().project.name + '.png', fullPage: true });
  await page.getByRole('button', { name: '설정', exact: true }).click();
  await expect(page.getByRole('heading', { name: '설정', exact: true })).toBeVisible();
  await expect(page.getByText('설정 연결 준비 중', { exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/settings-' + test.info().project.name + '.png', fullPage: true });
  await page.getByRole('button', { name: '계정 연결 해제' }).click();
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toBeVisible();
  await expect(page.getByLabel('API 키', { exact: true })).toHaveValue('');
  expect(errors).toEqual([]);
});
test('failed delete keeps dialog and original item; successful retry removes it', async ({ page }) => {
  const mock = await fixture(page, { failedDelete: true }); await login(page);
  await page.getByRole('button', { name: '삭제', exact: true }).click();
  await page.getByRole('button', { name: '영구 삭제', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('삭제 요청에 실패했습니다.');
  await expect(page.getByRole('dialog')).toBeVisible();
  mock.allowDelete();
  await page.getByRole('button', { name: '영구 삭제', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByText('조건에 맞는 기억이 없습니다.')).toBeVisible();
});
test('login outage stays on login and never shows fake connected UI', async ({ page }) => {
  await fixture(page, { failedLogin: true }); await page.goto('/');
  await page.getByLabel('사용자 ID', { exact: true }).fill('fixture');
  await page.getByLabel('API 키', { exact: true }).fill('mk_fixture');
  await page.getByRole('button', { name: '계정 연결', exact: true }).click();
  await expect(page.getByRole('alert')).toHaveText('서버에 연결할 수 없습니다.');
  await expect(page.getByRole('navigation')).toHaveCount(0);
});
test('companion contract: saved schedule remains pending until the robot applies it', async ({ page }) => {
  await fixture(page, { companion: true }); await login(page);
  await page.getByRole('button', { name: '로봇 관리', exact: true }).click();
  await expect(page.getByText('오프라인', { exact: true })).toBeVisible();
  await expect(page.getByText('시간표 적용 대기', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '설정 저장', exact: true }).click();
  await expect(page.getByText('서버 저장 완료 · 로봇 반영 상태 별도 확인')).toBeVisible();
  await expect(page.getByText('시간표 적용 대기', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '알림', exact: true })).toHaveCount(0);
});
test('legacy plaintext credential is purged and narrow viewport does not overflow', async ({ page }) => {
  await fixture(page);
  await page.addInitScript(() => localStorage.setItem('mindmate_active_user', JSON.stringify({ apiKey: 'legacy-fixture' })));
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('mindmate_active_user'))).toBeNull();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('expired authentication removes private data and returns to login', async ({ page }) => {
  const mock = await fixture(page); await login(page);
  await expect(page.getByText('시험용 기억입니다. 실제 사용자 데이터가 아닙니다.')).toBeVisible();
  mock.expire();
  await page.getByRole('button', { name: '기억 새로고침' }).click();
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toBeVisible();
  await expect(page.getByText('시험용 기억입니다. 실제 사용자 데이터가 아닙니다.')).toHaveCount(0);
});
test('editing a date-only task does not invent midnight', async ({ page }) => {
  await fixture(page, { companion: true }); await login(page);
  await page.getByRole('button', { name: '할 일', exact: true }).click();
  await page.getByRole('region', { name: '예정된 할 일' }).getByRole('button', { name: '수정', exact: true }).click();
  await page.getByLabel('날짜', { exact: true }).fill('2099-11-12');
  const sent = page.waitForRequest(r => r.url().endsWith('/api/v1/tasks/1') && r.method() === 'PATCH');
  await page.getByRole('dialog').getByRole('button', { name: '저장', exact: true }).click();
  const body = (await sent).postDataJSON();
  expect(body.due_date).toBe('2099-11-12'); expect(body.due_time).toBeNull(); expect(body.revision).toBe(1);
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('memory edit keeps draft on failure, saves and survives reload; stale edit can reload', async ({ page }) => {
  await fixture(page, { companion: true });
  let content='수정 전 기억', fail=true, conflict=false;
  await page.route('**/api/v1/facts', route => route.fulfill({json:{success:true,data:[{memory_id:1,content,created_at:'2026-11-10T02:00:00Z'}]}}));
  await page.route('**/api/v1/facts/1', route => {
    const body=route.request().postDataJSON();
    expect(body.expected_content).toBe(content);
    if (fail || conflict) return route.fulfill({status:conflict?409:502,json:{success:false,message:conflict?'다른 곳에서 변경됨':'저장 실패'}});
    content=body.content;
    return route.fulfill({json:{success:true,data:{updated:{content}}}});
  });
  await login(page);
  await page.getByRole('button',{name:'수정',exact:true}).click();
  await page.getByLabel('내용',{exact:true}).fill('수정한 기억');
  await page.getByRole('dialog').getByRole('button',{name:'저장',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('저장 실패');
  await expect(page.getByLabel('내용',{exact:true})).toHaveValue('수정한 기억');
  expect(content).toBe('수정 전 기억'); fail=false;
  await page.getByRole('dialog').getByRole('button',{name:'저장',exact:true}).click();
  await expect(page.locator('.memory-text')).toHaveText('수정한 기억');
  await page.reload(); await page.getByRole('button',{name:/^전체/}).click();
  await expect(page.locator('.memory-text')).toHaveText('수정한 기억');
  conflict=true;
  await page.getByRole('button',{name:'수정',exact:true}).click();
  await page.getByLabel('내용',{exact:true}).fill('충돌 초안');
  await page.getByRole('dialog').getByRole('button',{name:'저장',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('다른 곳에서 변경됨');
  await page.getByRole('button',{name:'닫고 새로고침'}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.locator('.memory-text')).toHaveText('수정한 기억');
});

test('task edits persist; delete can cancel, fail, retry and remove the actual row', async ({ page }) => {
  await fixture(page, { companion: true });
  await page.setViewportSize({width:320,height:720});
  let row:any={task_id:1,title:'수정 전 할 일',due_date:'2099-11-16',due_time:null,scheduled_at:null,time_precision:'date',timezone:'Asia/Seoul',status:'pending',revision:0};
  let failDelete=true, deleteCalls=0;
  await page.route(/\/api\/v1\/tasks(?:\?.*)?$/, route => route.fulfill({json:{success:true,data:taskPage(new URL(route.request().url()),row?[row]:[])}}));
  await page.route('**/api/v1/tasks/1', route => {
    const body=route.request().postDataJSON(); expect(body.revision).toBe(row.revision);
    if (route.request().method()==='PATCH') {row={...row,...body,revision:row.revision+1}; return route.fulfill({json:{success:true,data:row}});}
    deleteCalls++; expect(body.confirm).toBe(true);
    if (failDelete) return route.fulfill({status:502,json:{success:false,message:'삭제 실패'}});
    row=null; return route.fulfill({json:{success:true,data:{deleted:true}}});
  });
  await login(page); await page.getByRole('button',{name:'할 일',exact:true}).click();
  await page.getByRole('button',{name:'수정',exact:true}).click();
  await page.getByRole('dialog').getByLabel('할 일',{exact:true}).fill('연기한 할 일');
  await page.getByLabel('날짜',{exact:true}).fill('2099-11-20');
  await page.getByLabel('시간 (선택)',{exact:true}).fill('16:30');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:'test-results/task-edit-'+test.info().project.name+'.png',fullPage:true});
  await page.getByRole('dialog').getByRole('button',{name:'저장',exact:true}).click();
  await expect(page.locator('article')).toContainText('연기한 할 일');
  await page.reload(); await page.getByRole('button',{name:'할 일',exact:true}).click();
  await expect(page.locator('article')).toContainText('2099-11-20');
  await page.getByRole('button',{name:'수정',exact:true}).click();
  await expect(page.getByLabel('시간 (선택)',{exact:true})).toHaveValue('16:30');
  await page.getByLabel('시간 (선택)',{exact:true}).fill('');
  await page.getByRole('dialog').getByRole('button',{name:'저장',exact:true}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0); expect(row.due_time).toBeNull();
  await page.getByRole('button',{name:'삭제',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name:'취소',exact:true}).click(); expect(deleteCalls).toBe(0);
  await page.getByRole('button',{name:'삭제',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name:'삭제',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('삭제 실패'); expect(row).not.toBeNull();
  failDelete=false;
  await page.getByRole('dialog').getByRole('button',{name:'삭제',exact:true}).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByText('할 일이 없습니다.')).toBeVisible();
});

test('prototype opens directly; settings can switch accounts, retain selection and restore default', async ({ page }) => {
  await fixture(page, { prototype: true });
  await page.goto('/');
  await page.getByRole('button', { name: /^전체/ }).click();
  await expect(page.getByText('시험용 기억입니다. 실제 사용자 데이터가 아닙니다.')).toBeVisible();
  await expect(page.getByRole('heading', { name: '계정 연결', exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: '설정', exact: true }).click();
  await page.getByRole('button', { name: '계정 변경', exact: true }).click();
  await page.getByLabel('변경할 사용자 ID').fill('second');
  await page.getByLabel('변경할 API 키').fill('bad-key');
  await page.getByRole('button', { name: '이 계정 적용' }).click();
  await expect(page.getByRole('alert')).toHaveText('API 키를 확인해 주세요.');
  await expect(page.getByRole('heading', { name: '테스트 사용자' })).toBeVisible();
  await page.getByLabel('변경할 API 키').fill('mk_second_fixture');
  await page.getByRole('button', { name: '이 계정 적용' }).click();
  await expect(page.getByRole('heading', { name: '두 번째 사용자' })).toBeVisible();
  await page.reload();
  await page.getByRole('button', { name: '설정', exact: true }).click();
  await expect(page.getByRole('heading', { name: '두 번째 사용자' })).toBeVisible();
  await page.getByRole('button', { name: '기본 테스트 계정으로 돌아가기' }).click();
  await expect(page.getByRole('heading', { name: '테스트 사용자' })).toBeVisible();
});


test('memory date list expands newest-first results and supports an inclusive date range', async ({ page }) => {
  await fixture(page, { prototype: true });
  await page.route('**/api/v1/facts', route => route.fulfill({ json: { success: true, data: [
    { memory_id: 1, content: '오래된 기억', created_at: '2026-11-08T01:00:00Z', event_time: '2099-01-01' },
    { memory_id: 2, content: '가장 최근 기억', created_at: '2026-11-10T03:00:00Z' },
    { memory_id: 3, content: '중간 기억', created_at: '2026-11-09T01:00:00Z' },
    { memory_id: 4, content: '같은 날 이른 기억', created_at: '2026-11-10T01:00:00Z' },
  ] } }));
  await page.goto('/');
  await expect(page.getByRole('button', { name: '2026-11-10 2건' })).toBeVisible();
  await expect(page.locator('.memory-card')).toHaveCount(0);
  await page.getByRole('button', { name: /^전체/ }).click();
  await expect(page.locator('.memory-text')).toHaveText(['가장 최근 기억', '같은 날 이른 기억', '중간 기억', '오래된 기억']);
  await page.getByRole('button', { name: '전체', exact: true }).click();
  await page.getByRole('button', { name: '2026-11-10 2건' }).click();
  await expect(page.locator('.memory-text')).toHaveText(['가장 최근 기억', '같은 날 이른 기억']);
  await page.getByRole('button', { name: '2026-11-10', exact: true }).click();
  await page.getByLabel('시작일', { exact: true }).fill('2026-11-08');
  await page.getByLabel('종료일', { exact: true }).fill('2026-11-09');
  await page.getByRole('button', { name: '기간 적용' }).click();
  await expect(page.locator('.memory-text')).toHaveText(['중간 기억', '오래된 기억']);
  await page.getByRole('button', { name: /2건 최신순/ }).click();
  await expect(page.locator('.memory-card')).toHaveCount(0);
  await page.getByRole('button', { name: /2건 최신순/ }).click();
  await page.getByLabel('기억 검색').fill('오래된');
  await expect(page.locator('.memory-text')).toHaveText(['오래된 기억']);
  await page.setViewportSize({ width: 320, height: 720 });
  await page.getByRole('button', { name: '2026-11-08 ~ 2026-11-09', exact: true }).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/memory-' + test.info().project.name + '.png', fullPage: true });
  await page.getByLabel('기억 검색').fill('');
  await page.getByRole('button', { name: /^전체/ }).click();
  await page.getByRole('button', { name: '대화 원문', exact: true }).click();
  await page.getByText('대화 원문 보기').click();
  await expect(page.getByText('시험용 대화 원문')).toBeVisible();
});

test('server without deliveries still lists upcoming and overdue tasks', async ({ page }) => {
  const serverNow = new Date('2026-11-10T03:00:00Z');
  await page.clock.install({ time: serverNow });
  await fixture(page, { prototype: true, companion: false });
  const base = { due_time: null, scheduled_at: null, status: 'pending', timezone: 'Asia/Seoul' };
  await page.route(/\/api\/v1\/tasks(?:\?.*)?$/, route => route.fulfill({ json: { success: true, data: taskPage(new URL(route.request().url()), [
    { ...base, task_id: 1, title: '다가오는 약속', due_date: '2026-11-10', due_time: '12:01', scheduled_at: '2026-11-10T12:01:00+09:00' },
    { ...base, task_id: 2, title: '날짜만 정한 일정', due_date: '2026-11-12' },
    { ...base, task_id: 3, title: '먼 일정', due_date: '2026-11-13' },
    { ...base, task_id: 4, title: '날짜 없는 계획', due_date: null },
    { ...base, task_id: 5, title: '지난 일정', due_date: '2026-11-09' },
    { ...base, task_id: 6, title: '완료 일정', due_date: '2026-11-11', status: 'completed' },
  ], serverNow) } }));
  await page.goto('/');
  await page.getByRole('button', { name: '할 일', exact: true }).click();
  await expect(page.getByRole('region', { name: '예정된 할 일' }).locator('article h3')).toHaveText(['다가오는 약속', '날짜만 정한 일정', '먼 일정']);
  await expect(page.getByRole('region', { name: '기한 지난 할 일' }).locator('article h3')).toHaveText(['지난 일정']);
  await expect(page.getByRole('button', { name: '알림', exact: true })).toHaveCount(0);
});


test('weekly grid keeps OFF selections, saves 24 boundary and restores after reload', async ({ page }) => {
  await fixture(page,{companion:true});await login(page);
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  const monday=page.getByRole('switch',{name:'월요일 알림',exact:true});
  const last=page.getByRole('button',{name:'월요일 23:00부터 24:00까지',exact:true});
  await expect(monday).toHaveAttribute('aria-checked','true');
  await expect(last).toHaveAttribute('aria-pressed','true');
  await monday.click();await expect(last).toHaveAttribute('aria-pressed','false');
  await monday.click();await expect(last).toHaveAttribute('aria-pressed','true');
  const first=page.getByRole('button',{name:'월요일 00:00부터 01:00까지',exact:true});
  await first.click();await expect(first).toHaveAttribute('aria-pressed','true');
  await page.getByRole('button',{name:'설정 저장',exact:true}).click();
  await expect(page.getByText('서버 저장 완료 · 로봇 반영 상태 별도 확인')).toBeVisible();
  await page.reload();await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await expect(page.getByRole('button',{name:'월요일 00:00부터 01:00까지',exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(page.getByRole('button',{name:'월요일 23:00부터 24:00까지',exact:true})).toHaveAttribute('aria-pressed','true');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.setViewportSize({width:320,height:760});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.evaluate(() => window.scrollTo(0,0));
  await page.screenshot({path:'test-results/weekly-'+test.info().project.name+'.png',fullPage:true});
});

test('weekly conflict retains edits and never reports save success', async ({ page }) => {
  await fixture(page,{companion:true,settingsFailure:409});await login(page);
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await page.getByRole('button',{name:'모든 시간 선택',exact:true}).click();
  await expect(page.getByText('주 168시간 선택',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'설정 저장',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('다른 곳에서');
  await expect(page.getByText('주 168시간 선택',{exact:true})).toBeVisible();
  await expect(page.getByText('서버 저장 완료 · 로봇 반영 상태 별도 확인')).toHaveCount(0);
});
