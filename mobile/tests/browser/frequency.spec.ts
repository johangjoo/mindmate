import { expect, test } from '@playwright/test';

test('account frequency keeps existing minute-level windows and reloads Pi changes', async ({ page }) => {
  let frequency = 'high', revision = 2;
  await page.clock.install();
  const windows = [{ day: 1, start: '09:15', end: '12:30' }];
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname.slice('/api/v1/'.length);
    let data: unknown = [];
    if (path === 'auth') data = { authenticated: true, defaultAvailable: false };
    if (path === 'profile') data = { userId:'a', userName:'계정 A', robotName:null };
    if (path === 'capabilities') data = { schemaAvailable:true, settings:true, device:true };
    if (path === 'device') data = {name:'Pi', online:true, applied_settings_version:revision};
    if (path === 'settings') {
      if (route.request().method() === 'PUT') {
        const body = route.request().postDataJSON();
        expect(body.settings_version).toBe(revision);
        expect(body.windows).toEqual(windows);
        frequency = body.proactive_frequency;
        revision++;
      }
      data = { enabled: true, timezone:'Asia/Seoul', windows, pause_until:null,
        proactive_frequency:frequency, settings_version:revision, applied_settings_version:null };
    }
    await route.fulfill({ json:{ success:true, data } });
  });
  await page.goto('/');
  await page.getByRole('button', {name:'로봇 관리', exact:true}).click();
  const picker = page.getByRole('combobox', {name:'선제개입 빈도'});
  await expect(picker).toHaveValue('high');
  await picker.selectOption({label:'필요할 때만'});
  await page.getByRole('button',{name:'설정 저장',exact:true}).click();
  await expect.poll(()=>frequency).toBe('low');
  await expect(picker).toHaveValue('low');
  frequency = 'medium'; revision++;
  await page.clock.fastForward(31000);
  await expect(picker).toHaveValue('medium');
  await picker.selectOption('low');
  frequency = 'high'; revision++;
  await page.clock.fastForward(31000);
  await expect(picker).toHaveValue('low');
  await page.getByRole('button',{name:'저장된 설정 불러오기'}).click();
  await expect(picker).toHaveValue('high');
});
