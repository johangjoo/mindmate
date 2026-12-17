import {test,expect} from '@playwright/test';
import {withVoices,realtimeVoices,liveVoices} from './voice-state';

const kind=page=>page.getByRole('combobox',{name:'음성 종류',exact:true});
const model=page=>page.getByRole('combobox',{name:'대화 모델',exact:true});
const builtin=page=>page.getByRole('combobox',{name:'기본 음성',exact:true});
const start=page=>page.getByRole('button',{name:'대화 시작',exact:true});
const record=(changes={})=>({request_id:'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',voice_id:'voice_test_one',
  name:'합성 음성',prompt:'  차분한 한국어 목소리\n원문 유지  ',status:'ready',
  created_at:'2026-12-02T00:00:00Z',updated_at:'2026-12-02T00:00:00Z',error:null,...changes});
const list=rows=>({voices:rows.filter(row=>row.voice_id!==null&&row.status!=='deleted'),
  requests:rows.filter(row=>row.voice_id===null),limits:{name_chars:256,prompt_chars:2000,max_voices:5,max_pending_per_user:1,organization_voices:100}});

async function fixture(page,{mode='realtime',kind:voiceKind='builtin',records=[]}={}) {
  let state=withVoices({type:'state',diagnostic:true,config_ready:true,active:false,mode:'idle',
    conversation_mode:mode,conversation_model:mode==='live'?'gpt-live-1.1':'gpt-realtime-2.1',
    camera_source:'simulated',camera_status:'off',camera_test_mode:'scene',camera_mode:'scene',
    tts_model:'qwen-0.6b',tts_model_choices:['cosyvoice','qwen-0.6b','qwen-1.7b'],output:'cosyvoice_tts',
    voice_library_available:true,voice_library_status:'ready',save_raw:false,
    memory_save:{schema:2,status:'idle',operation_id:0,session_id:null},
    metrics:{},logs:[],transcripts:[{id:1,role:'assistant',text:'합성 답변 원문'}],devices:[]});
  state.conversation_voices.realtime={kind:'builtin',builtin_voice:'cedar',tts_model:'qwen-0.6b',selection:null};
  state.conversation_voices.live={kind:'builtin',builtin_voice:'noeul',prompt_voice_id:null,tts_model:'qwen-1.7b',selection:null};
  state.conversation_voices[mode].kind=voiceKind;
  let socket,heartbeat,rows=records,promptHandler=null,cloneHandler=null;
  const commands=[],calls=[],cloneCalls=[],errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{
    getUserMedia:async()=>{throw new Error('Synthetic fixture blocks physical devices');}
  }}));
  await page.routeWebSocket('**/ws',ws=>{
    clearInterval(heartbeat);socket=ws;ws.send(JSON.stringify(state));
    const timer=setInterval(()=>ws.send(JSON.stringify(state)),400);heartbeat=timer;
    ws.onClose(()=>clearInterval(timer));ws.onMessage(raw=>commands.push(JSON.parse(raw)));
  });
  page.once('close',()=>clearInterval(heartbeat));
  await page.route('**/api/live/voices**',async route=>{
    const request=route.request(),url=new URL(request.url());
    const call={method:request.method(),path:url.pathname,body:request.postDataJSON()};calls.push(call);
    if(promptHandler&&await promptHandler(route,call))return;
    if(call.method==='GET'&&call.path==='/api/live/voices')return route.fulfill({json:list(rows)});
    if(call.method==='GET'&&call.path.includes('/requests/')){
      const row=rows.find(row=>row.request_id===call.path.split('/').at(-1));
      return route.fulfill({status:row?200:404,json:row||{error:'not_found'}});
    }
    return route.fulfill({status:503,json:{error:'synthetic_unavailable'}});
  });
  await page.route('**/api/voices**',async route=>{
    const request=route.request(),url=new URL(request.url());
    const call={method:request.method(),path:url.pathname,mode:url.searchParams.get('mode'),body:request.postDataJSON()};cloneCalls.push(call);
    if(cloneHandler&&await cloneHandler(route,call))return;
    return route.fulfill({json:{voices:[],selection:state.conversation_voices[state.conversation_mode].selection}});
  });
  await page.goto('/');await expect(page.getByText('프로그램 연결됨',{exact:true})).toBeVisible();
  return {commands,calls,cloneCalls,errors,state:()=>structuredClone(state),
    update(change){state={...state,...change};socket.send(JSON.stringify(state));},
    profile(mode,change){state={...state,conversation_voices:{...state.conversation_voices,[mode]:{...state.conversation_voices[mode],...change}}};socket.send(JSON.stringify(state));},
    prompt(fn){promptHandler=fn;},clones(fn){cloneHandler=fn;},records(value){rows=value;}};
}

test('Realtime ten and Live server voice lists use separate acknowledged selections',async({page})=>{
  const f=await fixture(page);
  await expect(page.getByRole('combobox',{name:'음성 출력',exact:true})).toHaveCount(0);
  await expect(builtin(page).locator('option')).toHaveCount(realtimeVoices.length);
  await expect(builtin(page)).toHaveValue('cedar');
  await builtin(page).selectOption('marin');
  expect(f.commands).toEqual([{type:'builtin_voice',mode:'realtime',voice:'marin'}]);
  await expect(builtin(page)).toHaveValue('cedar');await expect(start(page)).toBeDisabled();
  f.profile('realtime',{builtin_voice:'marin'});await expect(builtin(page)).toHaveValue('marin');
  await model(page).selectOption('live');
  f.update({conversation_mode:'live',conversation_model:'gpt-live-1.1'});
  await expect(builtin(page).locator('option')).toHaveCount(liveVoices.length);
  await expect(builtin(page)).toHaveValue('noeul');
  await builtin(page).selectOption('marin');f.profile('live',{builtin_voice:'marin'});
  await kind(page).selectOption('cloned_tts');f.profile('live',{kind:'cloned_tts'});
  await expect(page.getByRole('combobox',{name:'음성 모델',exact:true})).toHaveValue('qwen-1.7b');
  await model(page).selectOption('realtime');f.update({conversation_mode:'realtime',conversation_model:'gpt-realtime-2.1'});
  await expect(kind(page)).toHaveValue('builtin');await expect(builtin(page)).toHaveValue('marin');
  expect(f.state().conversation_voices.live.kind).toBe('cloned_tts');
  expect(f.cloneCalls).toEqual([]);expect(f.calls).toEqual([]);
});

test('voice contract rejects old schemas malformed profiles unknown IDs and mismatched clone models',async({page})=>{
  const f=await fixture(page),good=f.state();
  const badRows=[{...good.conversation_voices,realtime:{...good.conversation_voices.realtime,kind:'prompt'}},
    {...good.conversation_voices,live:{...good.conversation_voices.live,prompt_voice_id:'../not-a-voice'}},
    {...good.conversation_voices,realtime:{...good.conversation_voices.realtime,selection:{voice_id:'a'.repeat(32),revision:1,tts_model:'qwen-1.7b'}}}];
  for(const change of [{conversation_schema:1},{conversation_voice_schema:0},{conversation_voice_schema:'1'},
    {realtime_builtin_voices:[...realtimeVoices.slice(1),realtimeVoices[1]]},...badRows.map(conversation_voices=>({conversation_voices}))]){
    f.update({...good,...change});await expect(kind(page)).toBeDisabled();await expect(start(page)).toBeDisabled();
  }
  f.update(good);await expect(kind(page)).toBeEnabled();expect(f.commands).toEqual([]);
});

test('all voice choices lock during conversation close save lookup and generation',async({page})=>{
  const f=await fixture(page);
  const idle={active:false,mode:'idle',checking:false,stopping:false,voice_library_busy:false,prompt_voice_busy:false,manual_start_pending:false};
  for(const change of [{active:true,mode:'speaking'},{mode:'connecting'},{mode:'closing'},{mode:'saving'},
    {checking:true},{voice_library_busy:true},{prompt_voice_busy:true},{manual_start_pending:true}]){
    f.update({...idle,...change});await expect(model(page)).toBeDisabled();await expect(kind(page)).toBeDisabled();
    await expect(builtin(page)).toBeDisabled();await expect(start(page)).toBeDisabled();
  }
  f.update(idle);await expect(kind(page)).toBeEnabled();expect(f.commands).toEqual([]);
});

test('Live cloned selection uses the explicit mode query and preserves the Realtime profile',async({page})=>{
  const f=await fixture(page,{mode:'live',kind:'cloned_tts'}),rt=f.state().conversation_voices.realtime;
  const voice={voice_id:'a'.repeat(32),name:'모의 등록 목소리',status:'ready',transcript:'대사 원문',revision:1,duration_s:4,error:null};
  f.clones(async(route,call)=>{
    expect(call.mode).toBe('live');
    if(call.method==='GET'){await route.fulfill({json:{voices:[voice],selection:null}});return true;}
    if(call.method==='PUT'){
      f.profile('live',{selection:call.body,tts_model:call.body.tts_model});
      await route.fulfill({json:{selection:call.body}});return true;
    }return false;
  });
  await expect(page.getByText('문장별 합성 · 재생 중 마이크 입력 일시 차단')).toBeVisible();
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'이 목소리로 재생',exact:true}).click();
  await expect(page.getByRole('button',{name:'선택됨',exact:true})).toBeVisible();
  expect(f.state().conversation_voices.realtime).toEqual(rt);
  expect(f.cloneCalls.filter(call=>call.method==='PUT')).toHaveLength(1);
  expect(f.calls).toEqual([]);
});

test('browser microphone permission wait locks mode kind and Start without starting a conversation',async({page})=>{
  const f=await fixture(page,{mode:'live',kind:'cloned_tts'});
  await page.evaluate(()=>{
    window.__permissionRequested=false;
    navigator.mediaDevices.getUserMedia=()=>{window.__permissionRequested=true;return new Promise(()=>{});};
  });
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'녹음 시작',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>window.__permissionRequested)).toBeTruthy();
  await expect(model(page)).toBeDisabled();await expect(kind(page)).toBeDisabled();await expect(start(page)).toBeDisabled();
  await expect(page.getByText('마이크 권한 확인 중',{exact:true})).toBeVisible();
  expect(f.commands).toEqual([]);
});

test('prompt generation sends one explicit POST then polls the same UUID without selecting automatically',async({page})=>{
  const f=await fixture(page,{mode:'live',kind:'prompt'});let saved;
  f.prompt(async(route,call)=>{
    if(call.method==='POST'){
      saved=record({...call.body,voice_id:null,status:'creating'});f.records([saved]);
      await route.fulfill({status:202,json:saved});return true;
    }
    if(call.path.includes('/requests/')&&saved){
      expect(call.path.endsWith(saved.request_id)).toBeTruthy();saved={...saved,voice_id:'voice_generated_one',status:'ready'};
      f.records([saved]);await route.fulfill({json:saved});return true;
    }return false;
  });
  await expect(page.getByText('저장된 생성 음성 없음')).toBeVisible();
  await page.getByRole('textbox',{name:'생성 음성 이름',exact:true}).fill('원문 이름');
  await page.getByRole('textbox',{name:'목소리 설명',exact:true}).fill('  부드러운 한국어 목소리\n설명 유지  ');
  expect(f.calls.filter(call=>call.method==='POST')).toHaveLength(0);
  await page.getByRole('button',{name:'생성하고 저장',exact:true}).click();
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toBeVisible();
  expect(f.calls.filter(call=>call.method==='POST')).toHaveLength(1);expect(f.commands).toEqual([]);
  expect(saved.prompt).toBe('  부드러운 한국어 목소리\n설명 유지  ');
  await expect(start(page)).toBeDisabled();
  await page.getByRole('button',{name:'이 생성 음성 선택',exact:true}).click();
  expect(f.commands).toEqual([{type:'prompt_voice',voice_id:'voice_generated_one'}]);
  f.profile('live',{prompt_voice_id:'voice_generated_one'});
  await expect(page.getByRole('button',{name:'선택됨',exact:true})).toBeVisible();
  await expect(start(page)).toBeEnabled();
});

test('lost creation response keeps one request and checks its result without another POST',async({page})=>{
  const f=await fixture(page,{mode:'live',kind:'prompt'});let request;
  f.prompt(async(route,call)=>{
    if(call.method==='POST'){request=call.body;await route.abort();return true;}
    if(call.path.includes('/requests/')){
      expect(call.path.endsWith(request.request_id)).toBeTruthy();
      const saved=record({...request,voice_id:'voice_recovered'});f.records([saved]);await route.fulfill({json:saved});return true;
    }return false;
  });
  await expect(page.getByText('저장된 생성 음성 없음')).toBeVisible();
  await page.getByRole('textbox',{name:'생성 음성 이름',exact:true}).fill('연결 확인');
  await page.getByRole('textbox',{name:'목소리 설명',exact:true}).fill('합성 설명');
  await page.getByRole('button',{name:'생성하고 저장',exact:true}).click();
  await expect(page.getByRole('button',{name:'생성하고 저장',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'요청 결과 확인',exact:true}).click();
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toBeVisible();
  expect(f.calls.filter(call=>call.method==='POST')).toHaveLength(1);expect(f.commands).toEqual([]);
});

test('matching not-submitted marker releases creation without clearing inputs or automatic UUID retries',async({page})=>{
  await page.addInitScript(()=>{
    const original=crypto.randomUUID.bind(crypto);window.__promptUuidCalls=0;
    crypto.randomUUID=()=>{window.__promptUuidCalls++;return original();};
  });
  const f=await fixture(page,{mode:'live',kind:'prompt'}),requests=[];
  f.prompt(async(route,call)=>{
    if(call.method==='POST'){
      requests.push(call.body);
      await route.fulfill({status:422,json:{error:'synthetic_rejection',creation_outcome:'not_submitted',request_id:call.body.request_id}});
      return true;
    }return false;
  });
  await expect(page.getByText('저장된 생성 음성 없음')).toBeVisible();
  const nameInput=page.getByRole('textbox',{name:'생성 음성 이름',exact:true});
  const description=page.getByRole('textbox',{name:'목소리 설명',exact:true});
  const create=page.getByRole('button',{name:'생성하고 저장',exact:true});
  await nameInput.fill('원문 이름');await description.fill('  부드러운 목소리\n설명 유지  ');
  await create.click();
  await expect(page.getByRole('alert')).toHaveText('생성 요청이 거절되었습니다. 입력과 계정 상태를 확인해 주세요.');
  await expect(create).toBeEnabled();
  await expect(page.getByRole('button',{name:'요청 결과 확인',exact:true})).toHaveCount(0);
  await expect(nameInput).toHaveValue('원문 이름');await expect(description).toHaveValue('  부드러운 목소리\n설명 유지  ');
  expect(requests).toHaveLength(1);expect(await page.evaluate(()=>window.__promptUuidCalls)).toBe(1);
  expect(f.calls.filter(call=>call.path.includes('/requests/'))).toHaveLength(0);
  await create.click();
  await expect(create).toBeEnabled();expect(requests).toHaveLength(2);
  expect(requests[1].request_id).not.toBe(requests[0].request_id);
  expect(requests[1].name).toBe(requests[0].name);expect(requests[1].prompt).toBe(requests[0].prompt);
  expect(await page.evaluate(()=>window.__promptUuidCalls)).toBe(2);expect(f.commands).toEqual([]);
});

test('mismatched or absent not-submitted marker keeps the original uncertain request regardless of HTTP status',async({page})=>{
  const f=await fixture(page,{mode:'live',kind:'prompt'});
  const cases=[
    {status:422,detail:{creation_outcome:'not_submitted',request_id:'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'}},
    {status:422,detail:{creation_outcome:'not_submitted'}},
    {status:400,detail:{}},{status:429,detail:{}},{status:503,detail:{}},
    {status:422,detail:{creation_outcome:'unknown'},sameId:true},
  ];
  for(const row of cases){
    let request;
    f.prompt(async(route,call)=>{
      if(call.method==='POST'){
        request=call.body;
        await route.fulfill({status:row.status,json:{error:'synthetic_failure',...row.detail,
          ...(row.sameId?{request_id:request.request_id}:{})}});return true;
      }
      if(call.path.includes('/requests/')){
        expect(call.path.endsWith(request.request_id)).toBeTruthy();
        await route.fulfill({status:404,json:{error:'synthetic_not_found'}});return true;
      }return false;
    });
    await page.reload();await expect(page.getByText('저장된 생성 음성 없음')).toBeVisible();
    await page.getByRole('textbox',{name:'생성 음성 이름',exact:true}).fill('확인할 요청');
    await page.getByRole('textbox',{name:'목소리 설명',exact:true}).fill('설명 원문');
    const before=f.calls.filter(call=>call.method==='POST').length;
    const create=page.getByRole('button',{name:'생성하고 저장',exact:true});await create.click();
    await expect(page.getByRole('alert')).toHaveText('생성 결과 확인 필요 · 같은 요청의 결과를 확인해 주세요.');
    await expect(create).toBeDisabled();
    await page.getByRole('button',{name:'요청 결과 확인',exact:true}).click();
    await expect(page.getByRole('alert')).toHaveText('요청 결과 확인 실패 · 새로 생성하지 말고 결과 확인을 다시 시도해 주세요.');
    await expect(create).toBeDisabled();expect(f.calls.filter(call=>call.method==='POST')).toHaveLength(before+1);
  }
  expect(f.commands).toEqual([]);
});

test('unknown generation outcome stays unconfirmed and only ready voices can be selected',async({page})=>{
  const f=await fixture(page,{mode:'live',kind:'prompt',records:[record({voice_id:null,status:'outcome_unknown'})]});
  await expect(page.getByText('생성 결과 확인 필요',{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toHaveCount(0);
  await expect(start(page)).toBeDisabled();
  await page.getByRole('textbox',{name:'생성 음성 이름',exact:true}).fill('두 번째 생성');
  await page.getByRole('textbox',{name:'목소리 설명',exact:true}).fill('새 설명');
  await expect(page.getByRole('button',{name:'생성하고 저장',exact:true})).toBeDisabled();
  expect(f.calls.every(call=>call.method==='GET')).toBeTruthy();expect(f.commands).toEqual([]);
});

test('deletion requires confirmation and an uncertain result retains the voice until exact request GET confirms it',async({page})=>{
  const saved=record(),f=await fixture(page,{mode:'live',kind:'prompt',records:[saved]});
  f.prompt(async(route,call)=>{
    if(call.method==='DELETE'){await route.abort();return true;}
    if(call.path.includes('/requests/')){f.records([]);await route.fulfill({json:{...saved,status:'deleted'}});return true;}
    return false;
  });
  await page.getByRole('button',{name:'생성 음성 삭제',exact:true}).click();
  expect(f.calls.filter(call=>call.method==='DELETE')).toHaveLength(0);
  await page.getByRole('button',{name:'삭제 확인',exact:true}).click();
  await expect(page.getByRole('heading',{name:saved.name,exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'요청 결과 확인',exact:true}).click();
  await expect(page.getByRole('heading',{name:saved.name,exact:true})).toHaveCount(0);
  expect(f.calls.filter(call=>call.method==='DELETE')).toHaveLength(1);expect(f.commands).toEqual([]);
});

test('pending server requests recover on opening and reload without generating or selecting again',async({page})=>{
  const pending=record({voice_id:null,status:'creating'}),f=await fixture(page,{mode:'live',kind:'prompt',records:[pending]});
  f.prompt(async(route,call)=>{
    if(call.path.includes('/requests/')){const saved={...pending,status:'ready',voice_id:'voice_after_reload'};f.records([saved]);await route.fulfill({json:saved});return true;}
    return false;
  });
  await expect(model(page)).toBeDisabled();
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toBeVisible();
  expect(f.calls.every(call=>call.method==='GET')).toBeTruthy();expect(f.commands).toEqual([]);
});

test('prompt and model voice controls fit three widths and preserve original descriptions',async({page})=>{
  const saved=record(),f=await fixture(page,{mode:'live',kind:'prompt',records:[saved]});
  await expect(page.getByRole('textbox',{name:saved.name+' 음성 설명',exact:true})).toHaveValue(saved.prompt);
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await expect(page.locator('.settings')).toContainText('일정 먼저 처리 · 일반 기억은 5회마다 정리');
    await page.locator('.settings').screenshot({path:`test-results/conversation-voices-${width}.png`});
  }
  expect(f.commands).toEqual([]);expect(f.errors).toEqual([]);
});

test('prompt Unicode limits count code points and preserve valid supplementary characters',async({page})=>{
  const name='🎵'.repeat(130),prompt='🎵'.repeat(1100);
  const f=await fixture(page,{mode:'live',kind:'prompt',records:[record({name,prompt})]});
  await expect(page.getByRole('button',{name:'이 생성 음성 선택',exact:true})).toBeVisible();
  const nameInput=page.getByRole('textbox',{name:'생성 음성 이름',exact:true});
  const description=page.getByRole('textbox',{name:'목소리 설명',exact:true});
  await nameInput.fill(name);await description.fill(prompt);
  await expect(nameInput).toHaveValue(name);await expect(description).toHaveValue(prompt);
  await expect(page.getByRole('button',{name:'생성하고 저장',exact:true})).toBeEnabled();
  await nameInput.fill('🎵'.repeat(257));
  await expect(page.getByRole('button',{name:'생성하고 저장',exact:true})).toBeDisabled();
  expect(f.calls.every(call=>call.method==='GET')).toBeTruthy();expect(f.commands).toEqual([]);
});
