import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const sessionId='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const anotherSessionId='bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const idle=(operation_id=0)=>({schema:2,status:'idle',operation_id,session_id:null,
  raw:{status:'idle'},tasks:{status:'idle',session_id:null,counts:null,remaining:null},memory:{status:'idle',pending_count:null}});
const result=(changes={})=>({schema:2,status:'result',operation_id:1,session_id:sessionId,
  raw:{status:'saved'},tasks:{status:'done',session_id:sessionId,counts:null,remaining:null},
  memory:{status:'waiting',pending_count:1},...changes});

async function fixture(page) {
  let state={type:'state',diagnostic:true,config_ready:true,active:false,mode:'idle',
    conversation_schema:2,conversation_mode:'realtime',conversation_model:'gpt-realtime-2.1',live_voice:'noeul',
    camera_source:'simulated',camera_status:'off',camera_test_mode:'scene',camera_mode:'scene',
    output:'cosyvoice_tts',tts_model:'qwen-0.6b',tts_model_choices:['cosyvoice','qwen-0.6b','qwen-1.7b'],
    save_raw:false,memory_save:idle(),metrics:{},logs:[],transcripts:[],devices:[]};
  let socket,heartbeat;
  const commands=[];
  await page.routeWebSocket('**/ws',ws=>{
    clearInterval(heartbeat);
    socket=ws;ws.send(JSON.stringify(withVoices(state)));
    heartbeat=setInterval(()=>ws.send(JSON.stringify(withVoices(state))),500);
    ws.onClose(()=>clearInterval(heartbeat));
    ws.onMessage(raw=>commands.push(JSON.parse(raw)));
  });
  page.once('close',()=>clearInterval(heartbeat));
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return {commands,update(changes){state={...state,...changes};socket.send(JSON.stringify(withVoices(state)));},
    disconnect(){clearInterval(heartbeat);socket.close();}};
}

test('save is opt-in and notice separates schedules from general memory',async({page})=>{
  const f=await fixture(page), checkbox=page.getByRole('checkbox',{name:/대화 저장/});
  await expect(checkbox).not.toBeChecked();
  await expect(page.getByRole('combobox',{name:'캐릭터',exact:true})).toHaveCount(0);
  await expect(page.getByRole('combobox',{name:'음성 모델',exact:true})).toHaveValue('qwen-0.6b');
  await expect(page.getByTestId('memory-save-state')).toHaveText('이번 실행 저장 기록 없음');
  await expect(page.getByText(/선택 시 대화 종료 후 본인 계정에 원문 저장 · 일정 먼저 처리 · 일반 기억은 5회마다 정리/)).toBeVisible();
  await expect(page.getByText('전송 대기 원문은 이 기기의 재전송 대기함에 보관')).toBeVisible();
  expect(f.commands).toEqual([]);
  await checkbox.click();
  expect(f.commands).toEqual([{type:'options',save_raw:true}]);
  await expect(checkbox).not.toBeChecked();
  f.update({save_raw:true,active:true});
  await expect(checkbox).toBeChecked();
  await expect(checkbox).toBeDisabled();
});

test('saving has one pending message without inventing intermediate acknowledgements',async({page})=>{
  const f=await fixture(page);
  f.update({memory_save:{...idle(1),status:'saving'}});
  await expect(page.getByTestId('memory-save-state')).toHaveText('대화 저장 · 일정·기억 처리 확인 중');
  for(const stage of ['raw','tasks','memory'])await expect(page.getByTestId(`memory-save-${stage}`)).toHaveCount(0);
  expect(f.commands).toEqual([]);
});

test('saving keeps controls locked while the microphone is shown off',async({page})=>{
  const f=await fixture(page),conversation=page.locator('.conversation');
  f.update({active:true,mode:'speaking',session_elapsed_s:61});
  await expect(conversation.locator('.voice-orb')).toHaveClass(/active/);
  await expect(conversation.locator('.elapsed')).toContainText('1:01');
  f.update({mode:'saving',stopping:false,memory_save:{...idle(1),status:'saving'}});
  await expect(conversation.getByText('마이크 꺼짐',{exact:true})).toBeVisible();
  await expect(conversation.getByText('실제 음성',{exact:true})).toHaveCount(0);
  await expect(conversation.locator('.voice-orb')).not.toHaveClass(/active/);
  await expect(conversation.locator('.elapsed')).toHaveCount(0);
  await expect(conversation.getByRole('heading',{name:'대화 저장 중',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'대화 종료',exact:true})).toBeDisabled();
  await expect(page.getByRole('checkbox',{name:/대화 저장/})).toBeDisabled();
  await expect(page.getByRole('combobox',{name:'음성 종류',exact:true})).toBeDisabled();
  await expect(page.getByRole('combobox',{name:'음성 모델',exact:true})).toBeDisabled();
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await conversation.screenshot({path:`test-results/t111-saving-${width}.png`});
  }
  f.update({active:false,mode:'idle',memory_save:result()});
  await expect(conversation.getByText('마이크 꺼짐',{exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeEnabled();
  await expect(page.getByRole('checkbox',{name:/대화 저장/})).toBeEnabled();
  expect(f.commands).toEqual([]);
});

test('raw and matched task completion survive pending or failed general memory',async({page})=>{
  const f=await fixture(page), raw=page.getByTestId('memory-save-raw'),tasks=page.getByTestId('memory-save-tasks'),memory=page.getByTestId('memory-save-memory');
  for(const pending_count of [1,2,3,4,5,6]){
    f.update({memory_save:result({memory:{status:'waiting',pending_count}})});
    await expect(raw).toHaveText('원문 저장 완료');
    await expect(tasks).toHaveText('일정 처리 완료');
    await expect(memory).toHaveText(`일반 기억 정리 대기 ${pending_count}/5`);
    await expect(memory).not.toContainText('완료');
  }
  f.update({memory_save:result({memory:{status:'unknown',pending_count:null}})});
  await expect(raw).toHaveText('원문 저장 완료');
  await expect(tasks).toHaveText('일정 처리 완료');
  await expect(memory).toHaveText('일반 기억 정리 확인 필요');
  expect(f.commands).toEqual([]);
});

test('general memory success never creates task completion or erases raw acknowledgement',async({page})=>{
  const f=await fixture(page);
  for(const tasks of [null,[],{status:'unknown'},{status:'saved'},{status:'done'}]){
    f.update({memory_save:result({tasks,memory:{status:'saved',pending_count:0}})});
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 완료');
  }
  expect(f.commands).toEqual([]);
});

test('task pending busy remaining and unregistered stay distinct without global queue numbers',async({page})=>{
  const f=await fixture(page);
  for(const [status,text] of [['pending','일정 처리 대기'],['busy','일정 처리 중'],['remaining','일정 처리 대기'],['not_registered','일정 처리 등록 없음']]){
    f.update({memory_save:result({tasks:{status,remaining:37},memory:{status:'not_queued',pending_count:null}})});
    await expect(page.getByTestId('memory-save-tasks')).toHaveText(text);
    await expect(page.getByTestId('memory-save-state')).not.toContainText('37');
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 대상 아님');
  }
  expect(f.commands).toEqual([]);
});

test('task done requires an exactly matching session and confirmed raw upload',async({page})=>{
  const f=await fixture(page);
  for(const id of [anotherSessionId,sessionId.toUpperCase(),null,undefined,'',17]){
    f.update({memory_save:result({tasks:{status:'done',session_id:id}})});
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
  }
  for(const raw of [{status:'pending'},{status:'unknown'},null,[]]){
    f.update({memory_save:result({raw})});
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 대기 1/5');
  }
  f.update({memory_save:result({session_id:null,tasks:{status:'done',session_id:null}})});
  await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 확인 필요');
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
  f.update({memory_save:result()});
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
  expect(f.commands).toEqual([]);
});

test('legacy 32 hex and uppercase session IDs confirm only identical original strings',async({page})=>{
  const f=await fixture(page),legacy=sessionId.replaceAll('-','');
  for(const id of [legacy,legacy.toUpperCase(),sessionId.toUpperCase()]){
    f.update({memory_save:result({session_id:id,tasks:{status:'done',session_id:id}})});
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 대기 1/5');
  }
  expect(f.commands).toEqual([]);
});

test('equivalent UUID bits with different formatting or case never confirm another task row',async({page})=>{
  const f=await fixture(page),legacy=sessionId.replaceAll('-','');
  for(const [rawId,taskId] of [[legacy,sessionId],[sessionId,legacy],
    [legacy,legacy.toUpperCase()],[sessionId.toUpperCase(),sessionId]]){
    f.update({memory_save:result({session_id:rawId,tasks:{status:'done',session_id:taskId}})});
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 대기 1/5');
  }
  expect(f.commands).toEqual([]);
});

test('task counts show only verified positive operations and reject malformed counts independently',async({page})=>{
  const f=await fixture(page), tasks=page.getByTestId('memory-save-tasks');
  const update=counts=>f.update({memory_save:result({tasks:{status:'done',session_id:sessionId,counts}})});
  update({created:1,updated:2,cancelled:0,completed:3});
  await expect(tasks).toHaveText('일정 처리 완료 · 생성 1 · 변경 2 · 완료 3');
  for(const counts of [null,undefined,{created:0,updated:0,cancelled:0,completed:0}]){
    update(counts);await expect(tasks).toHaveText('일정 처리 완료');
  }
  const invalid=[{},[],true,1,'1',{created:1,updated:0,cancelled:0},
    {created:1,updated:0,cancelled:0,completed:0,deleted:1}];
  for(const key of ['created','updated','cancelled','completed']){
    for(const value of [true,false,-1,1.5,'1',null,Number.MAX_SAFE_INTEGER+1])invalid.push({created:0,updated:0,cancelled:0,completed:0,[key]:value});
  }
  for(const counts of invalid){
    update(counts);await expect(tasks).toHaveText('일정 처리 확인 필요');
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 대기 1/5');
  }
  expect(f.commands).toEqual([]);
});

test('general memory counts preserve known zero and never coerce missing or malformed values',async({page})=>{
  const f=await fixture(page), memory=page.getByTestId('memory-save-memory');
  const update=(status,pending_count)=>f.update({memory_save:result({memory:{status,pending_count}})});
  for(const value of [undefined,null]){
    update('waiting',value);await expect(memory).toHaveText('일반 기억 정리 대기 · 회차 확인 필요');
  }
  update('waiting',0);await expect(memory).toHaveText('일반 기억 정리 대기 0/5');
  update('saved',0);await expect(memory).toHaveText('일반 기억 정리 완료');
  update('saved',2);await expect(memory).toHaveText('일반 기억 정리 완료 · 대기 2/5');
  for(const value of [-1,true,false,'2',1.5,[],{},Number.MAX_SAFE_INTEGER+1]){
    update('waiting',value);await expect(memory).toHaveText('일반 기억 정리 확인 필요');
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
  }
  expect(f.commands).toEqual([]);
});

test('legacy mixed schemas malformed envelopes and unknown stages fail closed',async({page})=>{
  const f=await fixture(page),panel=page.getByTestId('memory-save-state');
  const invalid=[null,[],{},result({schema:1,status:'saved'}),result({schema:3}),result({schema:true}),result({status:'saved'}),
    result({session_id:undefined}),result({session_id:sessionId+' '}),result({session_id:sessionId+'\n'}),
    result({session_id:'a'.repeat(31)}),result({session_id:'a'.repeat(33)}),result({session_id:'synthetic'})];
  for(const operation_id of [undefined,null,true,false,-1,1.5,'1',Number.MAX_SAFE_INTEGER+1])invalid.push(result({operation_id}));
  for(const value of invalid){
    f.update({memory_save:value});await expect(panel).toHaveText('저장 상태 확인 전');
    await expect(page.getByTestId('memory-save-tasks')).toHaveCount(0);
  }
  f.update({memory_save:result({memory:{status:'error',pending_count:null},pending_count:0})});
  await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 확인 필요');
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
  f.update({memory_save:result({raw:{status:'raw_saved'}})});
  await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 확인 필요');
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
  expect(f.commands).toEqual([]);
});

test('a new operation clears prior success and UI never caches task completion',async({page})=>{
  const f=await fixture(page);
  f.update({memory_save:result()});
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
  f.update({memory_save:idle(2)});
  await expect(page.getByTestId('memory-save-state')).toHaveText('이번 실행 저장 기록 없음');
  f.update({memory_save:result({operation_id:2,session_id:anotherSessionId,tasks:{status:'unknown',session_id:null}})});
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
  f.update({memory_save:result({operation_id:2,session_id:anotherSessionId,tasks:{status:'done',session_id:anotherSessionId},memory:{status:'unknown'}})});
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
  await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 확인 필요');
  expect(f.commands).toEqual([]);
});

test('disconnect hides stale success and reconnect renders the complete snapshot',async({page})=>{
  const f=await fixture(page),panel=page.getByTestId('memory-save-state');
  f.update({memory_save:result({memory:{status:'unknown'}})});
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
  f.disconnect();
  await expect(panel).toHaveText('저장 상태 연결 확인 필요');
  await expect(page.getByRole('checkbox',{name:/대화 저장/})).toBeDisabled();
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료');
  await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 확인 필요');
  expect(f.commands).toEqual([]);
});

test('extra raw or error payloads are not rendered and original transcript stays untouched',async({page})=>{
  const f=await fixture(page),original='  synthetic transcript\n원문 그대로  ';
  f.update({transcripts:[{id:1,role:'user',text:original}],memory_save:result({
    raw:{status:'saved',transcript:'private-extra-raw'},
    tasks:{status:'unknown',detail:'private-task-detail',last_result:{status:'done',session_id:sessionId}},
    memory:{status:'unknown',error:'private-transport-detail'}})});
  await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 확인 필요');
  await expect(page.getByTestId('memory-save-state')).not.toContainText(/private-/);
  expect(await page.locator('.transcripts .turn p').textContent()).toBe(original);
  expect(f.commands).toEqual([]);
});

test('independent save stages fit three widths without commands or horizontal overflow',async({page})=>{
  const f=await fixture(page),panel=page.getByTestId('memory-save-state');
  f.update({memory_save:result({tasks:{status:'done',session_id:sessionId,counts:{created:1,updated:2,cancelled:3,completed:4}},memory:{status:'unknown'}})});
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    await expect(page.getByTestId('memory-save-raw')).toHaveText('원문 저장 완료');
    await expect(page.getByTestId('memory-save-tasks')).toHaveText('일정 처리 완료 · 생성 1 · 변경 2 · 취소 3 · 완료 4');
    await expect(page.getByTestId('memory-save-memory')).toHaveText('일반 기억 정리 확인 필요');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    const box=await panel.boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(0);expect(box.x+box.width).toBeLessThanOrEqual(width);
    await page.locator('.settings').screenshot({path:`test-results/t111-memory-${width}.png`});
  }
  expect(f.commands).toEqual([]);
});
