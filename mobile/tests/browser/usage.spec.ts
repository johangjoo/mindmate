import { test, expect } from '@playwright/test';

test('usage timing shows completed, interrupted and active records, pagination, errors and account clearing', async ({page}) => {
  let account = 'a', failure = false;
  const firstId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
  const row = { usage_id:firstId, user_id:'a', started_at:'2026-11-22T00:00:00Z', ended_at:'2026-11-22T00:01:05Z',
    duration_seconds:65, status:'completed', end_reason:'sleep', confirmed_only:false, character_id:'study' };
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url()); const path = url.pathname.replace('/api/v1/','');
    let data:any = null;
    if (path==='auth') data={authenticated:true,defaultAvailable:false};
    else if (path==='profile') data={userId:account,userName:account,robotName:null};
    else if (path==='capabilities') data={schemaAvailable:true,usage:true};
    else if (path==='auth/login') { account='b'; data={}; }
    else if (path==='facts') data=[];
    else if (path==='usage') {
      if (failure) return route.fulfill({status:502,json:{success:false,message:'사용시간 연결 실패'}});
      data={items:account==='b'?[]:url.searchParams.has('before')?[{...row,usage_id:'old',duration_seconds:3601}]:
        [row,{...row,usage_id:'broken',duration_seconds:30,status:'interrupted',confirmed_only:true},
        {...row,usage_id:'active',duration_seconds:15,status:'active',ended_at:null}],
        next_cursor:account==='a'&&!url.searchParams.has('before')?firstId:null};
    }
    await route.fulfill({json:{success:true,data}});
  });
  await page.goto('/');
  await page.getByRole('button',{name:'설정',exact:true}).click();
  const history=page.locator('.usage-history');
  await expect(history).toContainText('1분 5초');
  await expect(history).toContainText('연결 끊김');
  await expect(history).toContainText('대화 중');
  await expect(history).toContainText('마지막 연결 확인까지 기록');
  await history.getByRole('button',{name:'다음 기록 페이지'}).click();
  await expect(history).toContainText('1시간 1초');
  await history.getByRole('button',{name:'이전 기록 페이지'}).click();
  await expect(history).toContainText('1분 5초');
  await page.setViewportSize({width:320,height:740});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await history.screenshot({path:'test-results/usage-'+test.info().project.name+'.png'});
  failure=true;
  await history.getByRole('button',{name:'사용시간 새로고침'}).click();
  await expect(history.getByRole('alert')).toContainText('사용시간 연결 실패');
  await expect(history).not.toContainText('사용 기록이 없습니다.');
  failure=false;
  await history.getByRole('button',{name:'다시 시도'}).click();
  await expect(history).toContainText('1분 5초');
  await page.getByRole('button',{name:'계정 변경',exact:true}).click();
  await page.getByLabel('변경할 사용자 ID').fill('b');
  await page.getByLabel('변경할 API 키').fill('fixture');
  await page.getByRole('button',{name:'이 계정 적용'}).click();
  await expect(page.locator('.usage-history')).toContainText('사용 기록이 없습니다.');
  await expect(page.locator('.usage-history')).not.toContainText('1분 5초');
});
