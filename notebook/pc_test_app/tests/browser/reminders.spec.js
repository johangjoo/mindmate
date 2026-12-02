import {test,expect} from '@playwright/test';

const task=(changes={})=>({task_id:1,title:'  합성 일정\n제목 원문  ',status:'pending',overdue:true,
  due_date:'2026-11-30',due_time:'09:30',timezone:'Asia/Seoul',reminder_not_before:null,delete_after_delivery:false,...changes});
const delivery=(changes={})=>({delivery_id:'synthetic-delivery',title:'  합성 질문\n제목 원문  ',
  status:'completed',occurred_at:'2026-12-01T01:00:00Z',mobile_received_at:null,task_deleted_at:null,...changes});

async function fixture(page,changes={}) {
  let state={type:'state',diagnostic:false,config_ready:true,active:false,mode:'idle',
    camera_source:'simulated',camera_status:'off',camera_test_mode:'scene',camera_mode:'scene',scene:'rest',
    output:'cosyvoice_tts',tts_model:'qwen-0.6b',tts_model_choices:['cosyvoice','qwen-0.6b','qwen-1.7b'],
    save_raw:false,memory_save:{schema:2,status:'idle',operation_id:0,session_id:null},
    reminder_enabled:false,task_status:'connected',server_time:'2026-12-01T01:00:00Z',tasks:[],deliveries:[],
    decision:'알릴 일정 대기',metrics:{},logs:[],transcripts:[],devices:[],...changes};
  let socket,heartbeat;
  const commands=[],errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.routeWebSocket('**/ws',ws=>{
    clearInterval(heartbeat);socket=ws;ws.send(JSON.stringify(state));
    const interval=setInterval(()=>ws.send(JSON.stringify(state)),500);heartbeat=interval;
    ws.onClose(()=>clearInterval(interval));
    ws.onMessage(raw=>commands.push(JSON.parse(raw)));
  });
  page.once('close',()=>clearInterval(heartbeat));
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return {commands,errors,update(changes){state={...state,...changes};socket.send(JSON.stringify(state));},
    disconnect(){clearInterval(heartbeat);socket.close();}};
}

test('pending overdue rows remain visible with original title date time and timezone',async({page})=>{
  const upcoming=task({task_id:2,title:'다음 합성 일정',overdue:false,due_date:'2026-12-02'});
  const f=await fixture(page,{tasks:[task(),upcoming]}),card=page.getByTestId('reminder-card');
  const rows=card.getByTestId('reminder-task');
  await expect(rows).toHaveCount(2);
  expect(await rows.first().locator('strong').textContent()).toBe(task().title);
  await expect(rows.first().getByTestId('reminder-task-state')).toHaveText('지난 미완료 일정');
  await expect(rows.first()).toContainText('2026-11-30 09:30 (Asia/Seoul)까지');
  await expect(rows.nth(1).getByTestId('reminder-task-state')).toHaveCount(0);
  f.update({tasks:[task(),{...upcoming,overdue:true}]});
  await expect(card.getByTestId('reminder-task-state')).toHaveCount(2);
  await expect(card).not.toContainText('미완료 일정 없음');
  await expect(card).not.toContainText('일정 완료');
  f.update({tasks:[]});await expect(card.getByText('미완료 일정 없음',{exact:true})).toBeVisible();
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('missing kind preserves legacy reminder delivery and deletion receipt wording',async({page})=>{
  const f=await fixture(page,{tasks:[task({delete_after_delivery:true})],deliveries:[delivery()]}),card=page.getByTestId('reminder-card');
  const row=card.getByTestId('reminder-delivery');
  expect(await row.locator('strong').textContent()).toBe(delivery().title);
  await expect(row.locator('p')).toHaveText('PC 재생 완료 · 앱 표시 대기');
  await expect(row.locator('small')).toContainText('앱 표시 대기');
  await expect(card).toContainText('시험용 · PC 재생 완료 + 앱 표시 확인 후 Task 삭제');
  f.update({deliveries:[delivery({kind:'reminder',mobile_received_at:'2026-12-01T01:00:01Z'})]});
  await expect(row.locator('p')).toHaveText('PC·앱 전달 완료');
  f.update({deliveries:[delivery({kind:'reminder',task_deleted_at:'2026-12-01T01:00:02Z'})]});
  await expect(row.locator('p')).toHaveText('양쪽 전달 완료 · Task 삭제 확인');
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('followup playback completion is neither task completion nor a mobile receipt wait',async({page})=>{
  const f=await fixture(page,{tasks:[task()]}),card=page.getByTestId('reminder-card');
  for(const [status,label] of [['preparing','질문 준비 중'],['playing','질문 재생 중'],['completed','질문 재생 완료'],['interrupted','질문 재생 중단 또는 미완료']]){
    f.update({deliveries:[delivery({kind:'followup',status})]});
    const row=card.getByTestId('reminder-delivery');
    await expect(row.locator('p')).toHaveText('완료 확인 · '+label);
    await expect(row).not.toContainText(/앱 표시|일정 완료|응답 확인|무응답|다시 묻|Task 삭제/);
    await expect(card.getByTestId('reminder-task-state')).toHaveText('지난 미완료 일정');
  }
  f.update({deliveries:[delivery({kind:'followup',mobile_received_at:'2026-12-01T01:00:01Z',task_deleted_at:'2026-12-01T01:00:02Z'})]});
  const row=card.getByTestId('reminder-delivery');
  await expect(row.locator('p')).toHaveText('완료 확인 · 질문 재생 완료');
  await expect(row).not.toContainText(/앱 표시|Task 삭제/);
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('unsupported kinds never fall back to reminder or followup success',async({page})=>{
  const f=await fixture(page),card=page.getByTestId('reminder-card');
  for(const kind of [null,true,1,{},[],'FOLLOWUP','unknown','']){
    f.update({deliveries:[delivery({kind,task_deleted_at:'2026-12-01T01:00:02Z'})]});
    const row=card.getByTestId('reminder-delivery');
    await expect(row.locator('p')).toHaveText('알림 유형 확인 필요');
    await expect(row).not.toContainText(/질문 재생 완료|PC 재생 완료|Task 삭제|앱 표시/);
  }
  f.update({deliveries:[delivery({kind:'followup',status:'unsupported',occurred_at:'not-a-date'})]});
  await expect(card.getByTestId('reminder-delivery').locator('p')).toHaveText('완료 확인 · 전달 상태 확인 필요');
  await expect(card.getByTestId('reminder-delivery').locator('small')).toHaveText('시각 확인 필요');
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('malformed lists and task status cannot fabricate a confirmed empty or overdue state',async({page})=>{
  const f=await fixture(page),card=page.getByTestId('reminder-card');
  for(const value of [null,{},'invalid']){
    f.update({tasks:value,deliveries:value});
    await expect(card.getByText('일정 목록 확인 필요',{exact:true})).toBeVisible();
    await expect(card.getByText('전달 기록 확인 필요',{exact:true})).toBeVisible();
    await expect(card).not.toContainText('미완료 일정 없음');
  }
  f.update({tasks:[null],deliveries:[null]});
  await expect(card.getByText('일정 상태 확인 필요',{exact:true})).toBeVisible();
  await expect(card.getByText('전달 상태 확인 필요',{exact:true})).toBeVisible();
  for(const changes of [{status:undefined},{status:'completed'},{overdue:undefined},{overdue:'true'},{overdue:1}]){
    f.update({tasks:[task(changes)],deliveries:[]});
    await expect(card.getByTestId('reminder-task-state')).toHaveText('일정 상태 확인 필요');
    await expect(card).not.toContainText('지난 미완료 일정');
  }
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('diagnostic mode hides reminder controls even with overdue tasks and followups',async({page})=>{
  const f=await fixture(page,{diagnostic:true,reminder_enabled:true,tasks:[task()],deliveries:[delivery({kind:'followup'})],decision:'노트북 진단 · 자동 알림 꺼짐'});
  await expect(page.getByTestId('reminder-card')).toHaveCount(0);
  await expect(page.getByRole('checkbox',{name:'자동 알림',exact:true})).toHaveCount(0);
  await expect(page.getByText('진단 모드 · 자동 알림 꺼짐',{exact:true})).toBeVisible();
  f.update({deliveries:[delivery({kind:'followup',status:'playing'})]});
  await expect(page.getByTestId('reminder-card')).toHaveCount(0);
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('rendering updates during user conversation never send reminder or conversation commands',async({page})=>{
  const f=await fixture(page,{tasks:[task()],active:true,mode:'listening',session_elapsed_s:12,decision:'대화 중 · 추가 알림 보류'});
  await expect(page.getByText('대화 중 · 추가 알림 보류',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeDisabled();
  for(const status of ['preparing','playing','completed']){
    f.update({deliveries:[delivery({kind:'followup',status})]});
    await expect(page.getByTestId('reminder-task-state')).toHaveText('지난 미완료 일정');
  }
  f.update({mode:'saving',memory_save:{schema:2,status:'saving',operation_id:1,session_id:null}});
  await expect(page.getByText('마이크 꺼짐',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 종료',exact:true})).toBeDisabled();
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('automatic reminder selection remains explicit and disconnect disables it',async({page})=>{
  const f=await fixture(page),checkbox=page.getByRole('checkbox',{name:'자동 알림',exact:true});
  await expect(checkbox).not.toBeChecked();expect(f.commands).toEqual([]);
  await checkbox.click();expect(f.commands).toEqual([{type:'reminders',enabled:true}]);
  await expect(checkbox).not.toBeChecked();
  f.update({reminder_enabled:true});await expect(checkbox).toBeChecked();
  f.disconnect();await expect(checkbox).toBeDisabled();
  expect(f.errors).toEqual([]);
});

test('overdue and followup states fit desktop and narrow widths without changing original titles',async({page})=>{
  const title='  합성 일정 제목을 길게 표시해 줄바꿈과 원문 보존을 확인합니다\n두 번째 줄  ';
  const f=await fixture(page,{tasks:[task({title}),task({task_id:2,title:'다음 일정',overdue:false,due_date:'2026-12-02',due_time:null})],
    deliveries:[delivery({kind:'followup',title}),delivery({delivery_id:'legacy',title:'일반 알림'})]});
  const card=page.getByTestId('reminder-card');
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    await expect(card.getByText('완료 확인 · 질문 재생 완료',{exact:true})).toBeVisible();
    expect(await card.getByTestId('reminder-task').first().locator('strong').textContent()).toBe(title);
    expect(await card.getByTestId('reminder-delivery').first().locator('strong').textContent()).toBe(title);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    const box=await card.boundingBox();expect(box.x).toBeGreaterThanOrEqual(0);expect(box.x+box.width).toBeLessThanOrEqual(width);
    await card.screenshot({path:`test-results/t113-reminders-${width}.png`});
  }
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});
