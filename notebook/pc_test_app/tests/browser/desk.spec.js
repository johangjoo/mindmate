import {test,expect} from '@playwright/test';

test('sensor controls, automatic mode, STOP, return to idle',async({page})=>{
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  const pir=page.getByRole('switch',{name:'PIR 있음'});
  if(await pir.getAttribute('aria-checked')==='true')await pir.click();
  await pir.click();
  await expect(pir).toBeChecked();
  await page.getByRole('button',{name:'공부 중'}).click();
  await expect(page.getByText('공부 중 · 보류')).toBeVisible();
  await page.getByRole('button',{name:'노는 중'}).click();
  await expect(page.getByText('센서 조건 통과 · Task 연결 대기')).toBeVisible();
  await page.getByRole('button',{name:'대화 시작',exact:true}).click();
  await expect(page.getByRole('heading',{name:'응답 재생 중',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'공부 중'})).toHaveCount(0);
  await page.getByRole('button',{name:/손바닥 STOP/}).click();
  await expect(page.getByRole('heading',{name:'듣는 중',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'대화 종료',exact:true}).click();
  await expect(page.getByRole('button',{name:'공부 중'})).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeEnabled();
  expect(errors).toEqual([]);
  await page.screenshot({path:'test-results/desktop.png',fullPage:true});
});

test('reload keeps server inputs without reconnect commands; small viewport fits',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  await page.getByRole('button',{name:'공부 중'}).click();
  await page.reload();
  await expect(page.getByRole('button',{name:'공부 중'})).toHaveAttribute('aria-pressed','true');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await expect(page.getByRole('checkbox',{name:/대화 저장/})).not.toBeChecked();
  await page.screenshot({path:'test-results/mobile.png',fullPage:true});
});

test('new tab does not start voice and inputs disable on socket loss',async({page})=>{
  await page.addInitScript(()=>{
    const Native=window.WebSocket;
    window.__testSockets=[];
    window.WebSocket=class extends Native{constructor(...args){super(...args);window.__testSockets.push(this);}};
  });
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 종료',exact:true})).toBeDisabled();
  await page.context().setOffline(true);
  // Chromium offline emulation doesn't terminate an already-open WebSocket.
  await page.evaluate(()=>window.__testSockets.forEach(socket=>socket.close()));
  await expect(page.getByRole('switch',{name:'PIR 있음'})).toBeDisabled({timeout:10000});
  await page.context().setOffline(false);
});
