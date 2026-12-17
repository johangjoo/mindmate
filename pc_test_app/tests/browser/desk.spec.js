import {test,expect} from '@playwright/test';

async function setSave(page,enabled){
  const save=page.getByRole('checkbox',{name:/대화 저장/});
  await expect(save).toBeEnabled();
  if(await save.isChecked()!==enabled)await save.click();
  await expect(save).toBeChecked({checked:enabled});
  return save;
}

test('camera selection preview and conversation gating without hardware',async({page})=>{
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  await page.getByRole('button',{name:'카메라 켜기',exact:true}).click();
  await expect(page.getByAltText('카메라 미리보기')).toBeVisible();
  await expect(page.getByText('대화 대기 · 손 감지 꺼짐')).toBeVisible();
  await expect(page.getByText(/손바닥 1초 유지 · 엄지 제외/)).toBeVisible();
  await page.getByRole('button',{name:'대화 시작',exact:true}).click();
  await expect(page.getByRole('heading',{name:'말하는 중',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'카메라 끄기',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:/손바닥 STOP/}).click();
  await expect(page.getByRole('heading',{name:'듣는 중',exact:true})).toBeVisible();
  await expect(page.getByAltText('카메라 미리보기')).toBeVisible();
  await page.getByRole('button',{name:'대화 종료',exact:true}).click();
  await expect(page.getByRole('button',{name:'카메라 끄기',exact:true})).toBeEnabled();
  await page.setViewportSize({width:320,height:780});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:'test-results/stop-camera-320.png',fullPage:true});
  await page.getByRole('button',{name:'카메라 끄기',exact:true}).click();
  await expect(page.getByAltText('카메라 미리보기')).toHaveCount(0);
});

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
  await expect(page.getByRole('heading',{name:'말하는 중',exact:true})).toBeVisible();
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

test('saved conversation shows raw, immediate task, and P5 waiting separately',async({page,request})=>{
  expect((await request.post('/_test/save-scenario/waiting')).ok()).toBeTruthy();
  await page.goto('/');
  const save=await setSave(page,true);
  await page.getByRole('button',{name:'대화 시작',exact:true}).click();
  await expect(page.getByRole('heading',{name:'말하는 중',exact:true})).toBeVisible();
  await expect(save).toBeDisabled();
  await page.getByRole('button',{name:'대화 종료',exact:true}).click();
  await expect(page.getByTestId('save-raw')).toHaveText('저장 완료');
  await expect(page.getByTestId('save-tasks')).toHaveText('처리 완료');
  await expect(page.getByTestId('save-memory')).toHaveText('정리 대기 · 1회 대기');
  await setSave(page,false);
});

test('memory error preserves completed task in compact save status',async({page,request})=>{
  expect((await request.post('/_test/save-scenario/memory_failed')).ok()).toBeTruthy();
  await page.setViewportSize({width:320,height:780});
  await page.goto('/');
  await setSave(page,true);
  await page.getByRole('button',{name:'대화 시작',exact:true}).click();
  await expect(page.getByRole('heading',{name:'말하는 중',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'대화 종료',exact:true}).click();
  await expect(page.getByTestId('save-raw')).toHaveText('저장 완료');
  await expect(page.getByTestId('save-tasks')).toHaveText('처리 완료');
  await expect(page.getByTestId('save-memory')).toHaveText('정리 실패');
  await expect(page.getByRole('region',{name:'대화 저장 상태'})).toContainText('일정 처리 완료 · 기억 정리 상태 확인 필요');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:'test-results/save-partial-320.png',fullPage:true});
  await setSave(page,false);
  expect((await request.post('/_test/save-scenario/waiting')).ok()).toBeTruthy();
});

test('manual V3.5 captures a single round, compares three thresholds and cancels for voice',async({page})=>{
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  const trial=page.getByRole('region',{name:'YSI V3.5 행동 분석'});
  const start=trial.getByRole('button',{name:'테스트 1회'});
  await expect(start).toBeDisabled();
  await page.getByRole('button',{name:'카메라 켜기'}).click();
  await expect(start).toBeEnabled();
  await expect(trial).toContainText('사진 0/3');
  await start.click();
  await expect(trial).toContainText('사진 1/3');
  await expect(trial).toContainText('사진 2/3',{timeout:7000});
  await expect(trial).toContainText('사진 3/3 · 분석 중',{timeout:7000});
  await expect(trial).toContainText('말 걸기 가능 · 0.8점');
  await expect(trial).toContainText('playing video game');
  await expect(trial).toContainText('추론 0.31초');
  await trial.getByRole('button',{name:/필요할 때만/}).click();
  await expect(trial).toContainText('말 걸기 불가');
  await expect(trial).toContainText('점수 미달');
  await trial.getByRole('button',{name:/자주/}).click();
  await expect(trial).toContainText('말 걸기 가능');
  await page.setViewportSize({width:320,height:750});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:'test-results/scene-trial-320.png',fullPage:true});
  await start.click();
  await expect(trial).toContainText('사진 1/3');
  await page.getByRole('button',{name:'대화 시작',exact:true}).click();
  await expect(trial).toHaveCount(0);
  await expect(page.getByRole('heading',{name:'말하는 중'})).toBeVisible();
  await page.getByRole('button',{name:'대화 종료',exact:true}).click();
  await expect(trial).toContainText('사진 0/3');
  await expect(trial).not.toContainText('playing video game');
  await page.getByRole('button',{name:'카메라 끄기'}).click();
});

test('계정 답변 언어를 변경하고 다시 연결하면 유지된다', async ({page})=>{
  await page.goto('/');
  const language = page.getByRole('combobox',{name:'답변 언어'});
  await expect(language).toBeEnabled();
  await language.selectOption('ja');
  await expect(language).toHaveValue('ja');
  await page.reload();
  await expect(language).toHaveValue('ja');
  await language.selectOption('ko');
  await expect(language).toHaveValue('ko');
});
