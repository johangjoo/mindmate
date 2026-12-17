import { expect, test } from '@playwright/test';

test('exhibition setup, consumed alarm reset, conflict and account isolation', async ({page}) => {
  let account='demo', title:string|null=null, count=0, version=1, conflict=false;
  const writes:string[]=[];
  const versionTag = () => String(version).padStart(64,'0');
  await page.route('**/api/v1/**', async route => {
    const path=new URL(route.request().url()).pathname.slice('/api/v1/'.length);
    let data:unknown=null;
    if (path==='auth') data={authenticated:true,defaultAvailable:false};
    else if (path==='capabilities') data={schemaAvailable:true,exhibitionReminders:true};
    else if (path==='profile') data={userId:account,userName:account,robotName:null};
    else if (path==='facts') data=[];
    else if (path==='auth/login') { account='personal'; data={}; }
    else if (path==='exhibition/reminders') {
      if (route.request().method()==='GET') data=account==='demo' ?
        {enabled:true,version:versionTag(),used_count:count,outside_window_count:0,busy:false,
          needs_schedule:false,within_allowed_time:true,title} : {enabled:false};
      else {
        const body=route.request().postDataJSON();
        expect(body.confirm).toBe(true);
        expect(body.version).toBe(versionTag());
        expect(account).toBe('demo');
        if (conflict) return route.fulfill({status:409,json:{success:false,message:'일정 변경 · 새로고침'}});
        writes.push(body.action);
        if (body.action==='prepare') title=body.title;
        data={prepared:body.action==='prepare',restored:count};
        count=0;version++;
      }
    }
    return route.fulfill({json:{success:true,data}});
  });
  await page.goto('/');
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  const card=page.locator('article').filter({has:page.getByRole('heading',{name:'알람 등록',exact:true})});
  await expect(card.getByRole('button',{name:'알람 초기화'})).toBeDisabled();
  await card.getByRole('button',{name:'알람 등록'}).click();
  await expect(page.getByRole('dialog',{name:'알람 등록',exact:true})).toBeVisible();
  await expect(page.getByLabel('알람 제목')).toHaveValue('');
  await expect(page.getByRole('dialog').getByRole('button',{name:'등록',exact:true})).toBeDisabled();
  await page.getByLabel('알람 제목').fill('체험 일정');
  await page.getByRole('dialog').getByRole('button',{name:'등록',exact:true}).click();
  await expect(card.getByText('체험 일정',{exact:true})).toBeVisible();
  count=1;version++;
  await card.getByRole('button',{name:'새로고침',exact:true}).click();
  await card.getByRole('button',{name:'알람 초기화'}).click();
  await page.getByRole('dialog').getByRole('button',{name:'취소'}).click();
  expect(writes).toEqual(['prepare']);
  await card.getByRole('button',{name:'알람 초기화'}).click();
  conflict=true;
  await page.getByRole('dialog').getByRole('button',{name:'초기화',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('새로고침');
  await page.getByRole('button',{name:'닫고 새로고침'}).click();
  conflict=false;
  await card.getByRole('button',{name:'알람 초기화'}).click();
  await page.getByRole('dialog').getByRole('button',{name:'초기화',exact:true}).click();
  await expect(card).toContainText('복원할 알람 0개');
  expect(writes).toEqual(['prepare','reset']);
  await page.getByRole('button',{name:'설정',exact:true}).click();
  await page.getByRole('button',{name:'계정 변경',exact:true}).click();
  await page.getByLabel('변경할 사용자 ID').fill('personal');
  await page.getByLabel('변경할 API 키').fill('fake-personal');
  await page.getByRole('button',{name:'이 계정 적용'}).click();
  await expect(page.getByRole('heading',{name:'personal',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await expect(card).toHaveCount(0);
});
