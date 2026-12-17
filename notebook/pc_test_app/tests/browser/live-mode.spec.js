import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const realtime={conversation_schema:2,conversation_voice_schema:1,conversation_mode:'realtime',conversation_model:'gpt-realtime-2.1',live_voice:'noeul'};
const live={...realtime,conversation_mode:'live',conversation_model:'gpt-live-1.1'};
const selector=page=>page.getByRole('combobox',{name:'대화 모델',exact:true});
const start=page=>page.getByRole('button',{name:'대화 시작',exact:true});
const output=page=>page.getByRole('combobox',{name:'음성 종류',exact:true});
const voiceModel=page=>page.getByRole('combobox',{name:'음성 모델',exact:true});

async function fixture(page,changes={}) {
  let state={type:'state',diagnostic:true,config_ready:true,active:false,stopping:false,mode:'idle',
    checking:false,voice_library_busy:false,manual_start_pending:false,...realtime,
    camera_source:'simulated',camera_status:'off',camera_test_mode:'scene',camera_mode:'scene',scene:'rest',
    output:'cosyvoice_tts',tts_model:'qwen-0.6b',tts_model_choices:['cosyvoice','qwen-0.6b','qwen-1.7b'],
    custom_voice_selection:{voice_id:'a'.repeat(32),revision:2,tts_model:'qwen-0.6b'},
    voice_library_available:true,voice_library_status:'ready',tts_status:'준비됨',
    save_raw:false,memory_save:{schema:2,status:'idle',operation_id:0,session_id:null},
    metrics:{},logs:[],transcripts:[{id:1,role:'assistant',text:'  합성 응답\n원문 유지  '}],devices:[],
    session_elapsed_s:12,...changes};
  let socket,heartbeat,allowReconnect=true;
  const commands=[],voiceRequests=[],cameraRequests=[],errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>{
    window.__liveTestMediaCalls=0;
    Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{
      getUserMedia:async()=>{window.__liveTestMediaCalls++;throw new Error('Synthetic test blocks device access');}
    }});
  });
  await page.route('**/api/voices**',route=>{
    voiceRequests.push(route.request().method());
    return route.fulfill({json:{voices:[],selection:null}});
  });
  await page.route('**/api/camera.jpg*',route=>{cameraRequests.push(route.request().url());return route.abort();});
  await page.routeWebSocket('**/ws',ws=>{
    if(!allowReconnect){ws.close();return;}
    clearInterval(heartbeat);socket=ws;ws.send(JSON.stringify(withVoices(state)));
    const timer=setInterval(()=>ws.send(JSON.stringify(withVoices(state))),400);heartbeat=timer;
    ws.onClose(()=>clearInterval(timer));
    ws.onMessage(raw=>commands.push(JSON.parse(raw)));
  });
  page.once('close',()=>clearInterval(heartbeat));
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return {commands,voiceRequests,cameraRequests,errors,
    update(changes){state={...state,...changes};if(allowReconnect)socket.send(JSON.stringify(withVoices(state)));},
    error(message){socket.send(JSON.stringify({type:'error',message}));},
    disconnect(){allowReconnect=false;clearInterval(heartbeat);socket.close();},
    reconnect(){allowReconnect=true;}};
}

test('conversation selection waits for the exact server acknowledgement and preserves voice settings',async({page})=>{
  const f=await fixture(page);
  await expect(selector(page)).toHaveValue('realtime');
  await selector(page).selectOption('live');
  expect(f.commands).toEqual([{type:'conversation_mode',mode:'live'}]);
  await expect(selector(page)).toHaveValue('realtime');
  await expect(selector(page)).toBeDisabled();
  await expect(start(page)).toBeDisabled();
  await expect(page.getByText('대화 모델 변경 확인 중')).toBeVisible();
  f.update({notice:'합성 상태 갱신'});
  await expect(selector(page)).toHaveValue('realtime');
  await expect(start(page)).toBeDisabled();
  f.update({...live,notice:''});
  await expect(selector(page)).toHaveValue('live');
  await expect(selector(page)).toBeEnabled();
  await expect(start(page)).toBeEnabled();
  await expect(output(page)).toBeEnabled();
  await expect(output(page)).toHaveValue('builtin');
  await expect(voiceModel(page)).toBeDisabled();
  await expect(voiceModel(page)).toHaveValue('qwen-0.6b');
  await expect(page.getByRole('combobox',{name:'기본 음성',exact:true})).toHaveValue('noeul');
  await expect(page.locator('.turn.assistant p')).toHaveText('  합성 응답\n원문 유지  ');
  await selector(page).selectOption('realtime');
  await expect(selector(page)).toHaveValue('live');
  f.update(realtime);
  await expect(selector(page)).toHaveValue('realtime');
  await expect(output(page)).toBeEnabled();
  await expect(output(page)).toHaveValue('cloned_tts');
  await expect(voiceModel(page)).toBeEnabled();
  await expect(voiceModel(page)).toHaveValue('qwen-0.6b');
  expect(f.commands).toEqual([{type:'conversation_mode',mode:'live'},{type:'conversation_mode',mode:'realtime'}]);
  expect(f.voiceRequests).toEqual([]);expect(f.cameraRequests).toEqual([]);expect(f.errors).toEqual([]);
});

test('conversation selection locks during active connecting saving voice work checking and manual start',async({page})=>{
  const f=await fixture(page);
  const idle={active:false,mode:'idle',stopping:false,checking:false,voice_library_busy:false,manual_start_pending:false};
  for(const change of [{active:true,mode:'speaking'},{mode:'connecting'},{mode:'closing'},{mode:'saving'},
    {voice_library_busy:true},{checking:true},{stopping:true},{manual_start_pending:true}]) {
    f.update({...idle,...change});
    await expect(selector(page)).toBeDisabled();
    await expect(start(page)).toBeDisabled();
  }
  f.update(idle);
  await expect(selector(page)).toBeEnabled();
  await expect(start(page)).toBeEnabled();
  expect(f.commands).toEqual([]);
});

test('old unknown and inconsistent conversation contracts never unlock diagnostic voice',async({page})=>{
  const f=await fixture(page);
  for(const change of [{conversation_schema:undefined},{conversation_schema:0},{conversation_schema:1},
    {conversation_schema:'2'},{conversation_schema:true},{conversation_mode:'unknown'},
    {conversation_model:'gpt-live-1.1'},{...live,live_voice:'unknown'},
    {...live,conversation_voice_schema:undefined},{...live,conversation_model:'gpt-realtime-2.1'}]) {
    f.update({...realtime,...change});
    await expect(selector(page)).toBeDisabled();
    await expect(selector(page)).toHaveValue('');
    await expect(start(page)).toBeDisabled();
    await expect(output(page)).toBeDisabled();
    await expect(voiceModel(page)).toBeDisabled();
    await expect(page.getByRole('combobox',{name:'기본 음성',exact:true})).toHaveCount(0);
  }
  f.update(realtime);
  await expect(selector(page)).toBeEnabled();
  expect(f.commands).toEqual([]);
});

test('only diagnostic mode exposes the selector and unsupported Live cannot start',async({page})=>{
  const f=await fixture(page,{diagnostic:false,tasks:[],deliveries:[]});
  await expect(selector(page)).toHaveCount(0);
  await expect(start(page)).toBeEnabled();
  f.update(live);
  await expect(selector(page)).toHaveCount(0);
  await expect(start(page)).toBeDisabled();
  await expect(output(page)).toHaveCount(0);
  expect(f.commands).toEqual([]);
});

test('rejected selection retains the confirmed mode and socket loss clears pending without commands',async({page})=>{
  const f=await fixture(page);
  await selector(page).selectOption('live');
  f.error('합성 선택 거절');
  await expect(selector(page)).toHaveValue('realtime');
  await expect(selector(page)).toBeEnabled();
  await expect(start(page)).toBeEnabled();
  await selector(page).selectOption('live');
  await expect(selector(page)).toBeDisabled();
  f.disconnect();
  await expect(page.getByText('다시 연결 중',{exact:true})).toBeVisible();
  await expect(start(page)).toBeDisabled();
  await expect(selector(page)).toBeDisabled();
  f.update(live);f.reconnect();
  await page.reload();
  await expect(selector(page)).toHaveValue('live');
  await expect(start(page)).toBeEnabled();
  expect(f.commands).toEqual([{type:'conversation_mode',mode:'live'},{type:'conversation_mode',mode:'live'}]);
});

test('Live starts without a TTS requirement and STOP waits for server closure before manual restart',async({page})=>{
  const f=await fixture(page,{...live,tts_status:'연결 안 됨'});
  await expect(start(page)).toBeEnabled();
  await expect(page.getByText('음성 서버 연결 실패 · 서버와 연결 설정 확인 필요')).toHaveCount(0);
  await expect(page.getByText('현재 음성에서 미사용',{exact:true})).toBeVisible();
  await expect(page.getByText('Live STOP은 대화를 종료합니다.',{exact:true})).toBeVisible();
  await start(page).click();
  expect(f.commands).toEqual([{type:'start'}]);
  f.update({active:true,mode:'speaking',camera_mode:'hand'});
  await expect(page.locator('.elapsed')).toContainText('Live 자체 음성 · Noeul');
  await page.getByRole('button',{name:/손바닥 STOP/}).click();
  expect(f.commands).toEqual([{type:'start'},{type:'stop'}]);
  await expect(start(page)).toBeDisabled();
  f.update({active:false,mode:'idle',camera_mode:'scene'});
  await expect(start(page)).toBeEnabled();
  await expect(selector(page)).toHaveValue('live');
  await expect(page.getByTestId('reminder-card')).toHaveCount(0);
  await expect.poll(()=>page.evaluate(()=>window.__liveTestMediaCalls)).toBe(0);
  expect(f.voiceRequests).toEqual([]);expect(f.cameraRequests).toEqual([]);
  expect(f.commands).toEqual([{type:'start'},{type:'stop'}]);
});

test('Live disables voice library requests and recording without discarding saved output values',async({page})=>{
  const f=await fixture(page,{...live,output:'realtime_audio',tts_model:'qwen-1.7b',
    custom_voice_selection:{voice_id:'a'.repeat(32),revision:2,tts_model:'qwen-1.7b'}});
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  await expect(page.getByRole('button',{name:'목록 새로고침',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'녹음 시작',exact:true})).toBeDisabled();
  await expect(page.getByRole('textbox',{name:'목소리 이름',exact:true})).toBeDisabled();
  await expect(output(page)).toHaveValue('builtin');
  await expect(voiceModel(page)).toHaveValue('qwen-1.7b');
  await expect(page.getByTestId('voice-model-settings')).toContainText('선택은 보관됨');
  expect(f.voiceRequests).toEqual([]);expect(f.commands).toEqual([]);
  expect(await page.evaluate(()=>window.__liveTestMediaCalls)).toBe(0);
});

test('Live saving keeps the microphone off and all conversation choices locked',async({page})=>{
  const f=await fixture(page,{...live,active:true,mode:'saving',save_raw:true,
    memory_save:{schema:2,status:'saving',operation_id:3,session_id:null}});
  await expect(page.getByText('마이크 꺼짐',{exact:true})).toBeVisible();
  await expect(page.locator('.voice-orb')).not.toHaveClass(/active/);
  await expect(selector(page)).toBeDisabled();
  await expect(start(page)).toBeDisabled();
  await expect(page.getByRole('button',{name:'대화 종료',exact:true})).toBeDisabled();
  await expect(page.getByTestId('memory-save-state')).toContainText('저장');
  expect(f.commands).toEqual([]);
});

test('Live closing shows the microphone off and waits without claiming memory saving',async({page})=>{
  const f=await fixture(page,{...live,active:true,mode:'closing'});
  await expect(page.getByRole('heading',{name:'대화 종료 중',exact:true})).toBeVisible();
  await expect(page.getByText('마이크 꺼짐',{exact:true})).toBeVisible();
  await expect(page.locator('.voice-orb')).not.toHaveClass(/active/);
  await expect(selector(page)).toBeDisabled();
  await expect(start(page)).toBeDisabled();
  await expect(page.getByRole('button',{name:'종료 중',exact:true})).toBeDisabled();
  await expect(page.getByRole('heading',{name:'대화 저장 중',exact:true})).toHaveCount(0);
  expect(f.commands).toEqual([]);
});

test('Live connection timing uses its own metric and never borrows Realtime or TTS values',async({page})=>{
  const f=await fixture(page,{...live,metrics:{live_connect_ms:250,realtime_connect_ms:900,tts_first_chunk_ms:120}});
  await page.getByText('구간별 보기',{exact:true}).click();
  const metrics=page.locator('.measurements');
  const timing=metrics.locator('dt').filter({hasText:'Live 연결'}).locator('xpath=following-sibling::dd[1]');
  await expect(timing).toHaveText('250 ms');
  await expect(metrics.locator('dt').filter({hasText:'합성 첫 조각'}).locator('xpath=following-sibling::dd[1]')).toHaveText('—');
  f.update({metrics:{realtime_connect_ms:900,tts_first_chunk_ms:120}});
  await expect(timing).toHaveText('—');
  expect(f.commands).toEqual([]);
});

test('Realtime STOP keeps listening while voice model controls stay locked during the conversation',async({page})=>{
  const f=await fixture(page,{active:true,mode:'speaking',custom_voice_selection:null,camera_mode:'hand'});
  await expect(voiceModel(page)).toBeDisabled();
  await expect(voiceModel(page)).toHaveValue('qwen-0.6b');
  await page.getByRole('button',{name:/손바닥 STOP/}).click();
  f.update({mode:'listening'});
  await expect(page.getByRole('heading',{name:'듣는 중',exact:true})).toBeVisible();
  await expect(start(page)).toBeDisabled();
  await expect(page.getByText('Live STOP은 대화를 종료합니다.',{exact:true})).toHaveCount(0);
  expect(f.commands).toEqual([{type:'stop'}]);
});

test('Live settings fit three widths while original transcript and memory notices stay unchanged',async({page})=>{
  const f=await fixture(page,live);
  for(const width of [1280,390,320]) {
    await page.setViewportSize({width,height:1000});
    await expect(selector(page)).toBeVisible();
    await expect(page.getByRole('combobox',{name:'기본 음성',exact:true})).toHaveValue('noeul');
    await expect(page.locator('.settings')).toContainText('일정 먼저 처리 · 일반 기억은 5회마다 정리');
    await expect(page.locator('.turn.assistant p')).toHaveText('  합성 응답\n원문 유지  ');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    const box=await page.locator('.settings').boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(0);expect(box.x+box.width).toBeLessThanOrEqual(width);
    await page.locator('.settings').screenshot({path:`test-results/live-mode-${width}.png`});
  }
  expect(f.commands).toEqual([]);expect(f.voiceRequests).toEqual([]);expect(f.errors).toEqual([]);
});
