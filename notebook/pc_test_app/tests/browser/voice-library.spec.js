import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const id='a'.repeat(32);
const ready={voice_id:id,name:'시험 목소리',status:'ready',transcript:'합성 시험 대사',revision:1,duration_s:4,
  created_at:'2026-11-29T00:00:00Z',updated_at:'2026-11-29T00:00:00Z',error:null};
const choice={voice_id:id,revision:1,tts_model:'qwen-0.6b'};
const initial={type:'state',diagnostic:true,config_ready:true,mode:'idle',active:false,output:'cosyvoice_tts',
  conversation_schema:2,conversation_mode:'realtime',conversation_model:'gpt-realtime-2.1',live_voice:'noeul',
  tts_model:'cosyvoice',tts_model_choices:['cosyvoice','qwen-0.6b','qwen-1.7b'],voice_library_available:true,
  voice_library_status:'ready',custom_voice_selection:null,camera_source:'simulated',camera_status:'off',camera_mode:'scene',
  metrics:{},logs:[],transcripts:[],devices:[]};

async function fixture(page,{voices=[],selection=null,clock=false}={}){
  if(clock)await page.clock.install();
  let state={...initial,custom_voice_selection:selection,tts_model:selection?.tts_model||'cosyvoice'},socket,rows=voices,selected=selection,connected=true,interceptor=null;
  const calls=[],commands=[];
  await page.routeWebSocket('**/ws',ws=>{socket=ws;ws.send(JSON.stringify(withVoices(state)));ws.onMessage(raw=>commands.push(JSON.parse(raw)));
    const heartbeat=setInterval(()=>{if(connected)ws.send(JSON.stringify(withVoices(state)));},500);ws.onClose(()=>clearInterval(heartbeat));});
  await page.route('**/api/voices**',async route=>{
    const req=route.request(),url=new URL(req.url());calls.push({method:req.method(),path:url.pathname,query:url.search,body:req.postDataBuffer()});
    if(interceptor&&await interceptor(route,req))return;
    if(req.method()==='GET')return route.fulfill({json:{voices:rows,selection:selected,limits:{max_upload_bytes:10485760,min_seconds:3,max_seconds:30,max_voices:5},supported_models:['qwen-0.6b','qwen-1.7b']}});
    if(req.method()==='POST'){rows=[{...ready,status:'processing',transcript:'',revision:0,name:url.searchParams.get('name')}];return route.fulfill({status:202,json:rows[0]});}
    if(req.method()==='PATCH'){rows=[{...rows[0],status:'ready',transcript:JSON.parse(req.postData()).transcript,revision:rows[0].revision+1}];return route.fulfill({json:rows[0]});}
    if(req.method()==='PUT'){const value=JSON.parse(req.postData());selected=value.voice_id?value:null;state={...state,custom_voice_selection:selected,tts_model:selected?.tts_model||'cosyvoice',output:'cosyvoice_tts'};socket.send(JSON.stringify(withVoices(state)));return route.fulfill({json:{selection:selected}});}
    if(req.method()==='DELETE'){rows=[];selected=null;return route.fulfill({json:{deleted:true,selection:null}});}
    return route.fulfill({status:400,json:{error:'invalid_voice_request'}});
  });
  await page.goto('/');await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return{calls,commands,rows(value){rows=value;},intercept(fn){interceptor=fn;},update(change){state={...state,...change};socket.send(JSON.stringify(withVoices(state)));},disconnect(){connected=false;socket.close();}};
}

function wav(){
  const b=Buffer.alloc(44+16000*4*2);b.write('RIFF');b.writeUInt32LE(b.length-8,4);b.write('WAVEfmt ',8);
  b.writeUInt32LE(16,16);b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(16000,24);
  b.writeUInt32LE(32000,28);b.writeUInt16LE(2,32);b.writeUInt16LE(16,34);b.write('data',36);b.writeUInt32LE(b.length-44,40);return b;
}

test('voice library file registration review selection default and deletion stay explicit',async({page})=>{
  const f=await fixture(page);
  expect(f.calls).toEqual([]);
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('저장된 목소리 없음',{exact:true})).toBeVisible();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  await page.getByLabel('목소리 이름',{exact:true}).fill('시험 목소리');
  const audio=wav();await page.getByLabel('음성 파일',{exact:true}).setInputFiles({name:'synthetic.wav',mimeType:'audio/wav',buffer:audio});
  await expect(page.getByLabel('등록 전 음성 미리듣기')).toBeVisible();
  expect(await page.getByLabel('등록 전 음성 미리듣기').evaluate(el=>el.paused)).toBeTruthy();
  await page.getByRole('button',{name:'등록',exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  const posted=f.calls.find(c=>c.method==='POST');expect(posted.body.equals(audio)).toBeTruthy();
  f.rows([{...ready,status:'review',revision:0}]);
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveValue('합성 시험 대사');
  await page.getByLabel('시험 목소리 대사 확인').fill('수정한 합성 대사');
  await page.getByRole('button',{name:'대사 저장',exact:true}).click();
  await expect(page.getByText('저장 완료',{exact:true})).toBeVisible();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveCount(0);
  await expect(page.getByRole('region',{name:'등록 진행',exact:true})).toHaveCount(0);
  await expect(page.getByLabel('목소리 이름',{exact:true})).not.toBeVisible();
  expect(f.calls.filter(c=>c.method==='POST')).toHaveLength(1);
  expect(f.calls.filter(c=>c.method==='PATCH')).toHaveLength(1);
  await page.getByLabel('시험 목소리 재생 모델').selectOption('qwen-1.7b');
  await page.getByRole('button',{name:'이 목소리로 재생',exact:true}).click();
  await expect(page.getByRole('combobox',{name:'음성 모델',exact:true})).toHaveValue('qwen-1.7b');
  expect(JSON.parse(f.calls.find(c=>c.method==='PUT').body)).toEqual({...choice,tts_model:'qwen-1.7b'});
  await page.getByRole('button',{name:'기본 목소리로 복귀',exact:true}).click();
  await expect(page.getByRole('combobox',{name:'음성 모델',exact:true})).toHaveValue('cosyvoice');
  await page.getByRole('button',{name:'삭제',exact:true}).click();
  expect(f.calls.filter(c=>c.method==='DELETE')).toHaveLength(0);
  await page.getByRole('button',{name:'목소리 삭제',exact:true}).click();
  await expect(page.getByText('저장된 목소리 없음',{exact:true})).toBeVisible();
  expect(f.commands).toEqual([]);
});

test('voice library recording requires click and stops tracks at 30 seconds or conversation start',async({page})=>{
  await page.addInitScript(()=>{
    window.micCalls=0;window.stoppedTracks=0;
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{window.micCalls++;return{getTracks:()=>[{stop:()=>window.stoppedTracks++}]};}}});
    window.MediaRecorder=class{
      static isTypeSupported(){return true;}
      constructor(){this.state='inactive';this.mimeType='audio/webm';}
      start(){this.state='recording';}
      stop(){this.state='inactive';this.ondataavailable?.({data:new Blob(['synthetic'],{type:this.mimeType})});this.onstop?.();}
    };
  });
  const f=await fixture(page,{clock:true});
  await page.getByText('목소리 등록',{exact:true}).click();await expect(page.getByText('저장된 목소리 없음',{exact:true})).toBeVisible();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  expect(await page.evaluate(()=>window.micCalls)).toBe(0);
  await page.getByRole('button',{name:'녹음 시작',exact:true}).click();
  for(let n=0;n<30;n++){f.update({});await page.clock.runFor(1000);}
  await expect(page.getByRole('button',{name:'녹음 종료',exact:true})).toBeDisabled();
  await expect(page.getByLabel('등록 전 음성 미리듣기')).toBeVisible();
  expect(await page.evaluate(()=>window.micCalls)).toBe(1);
  expect(await page.evaluate(()=>window.stoppedTracks)).toBeGreaterThan(0);
  await page.getByRole('button',{name:'녹음 시작',exact:true}).click();f.update({active:true,mode:'listening'});
  await expect(page.getByRole('button',{name:'녹음 종료',exact:true})).toBeDisabled();
  expect(await page.evaluate(()=>window.stoppedTracks)).toBeGreaterThan(1);
  expect(f.calls.every(c=>c.method==='GET')).toBeTruthy();
});

test('voice library rejects short capture and permission errors without upload',async({page})=>{
  await page.addInitScript(()=>{
    window.micMode='ok';window.stoppedTracks=0;
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{if(window.micMode==='denied')throw new DOMException('blocked','NotAllowedError');return{getTracks:()=>[{stop:()=>window.stoppedTracks++}]};}}});
    window.MediaRecorder=class{static isTypeSupported(){return true;}constructor(){this.state='inactive';this.mimeType='audio/webm';}start(){this.state='recording';}stop(){this.state='inactive';this.ondataavailable?.({data:new Blob(['x'])});this.onstop?.();}};
  });
  const f=await fixture(page);await page.getByText('목소리 등록',{exact:true}).click();await expect(page.getByText('저장된 목소리 없음',{exact:true})).toBeVisible();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'녹음 시작',exact:true}).click();await page.getByRole('button',{name:'녹음 종료',exact:true}).click();
  await expect(page.getByRole('alert')).toHaveText('3초 이상 녹음해 주세요.');
  await expect(page.getByLabel('등록 전 음성 미리듣기')).toHaveCount(0);
  await page.evaluate(()=>window.micMode='denied');await page.getByRole('button',{name:'녹음 시작',exact:true}).click();
  await expect(page.getByRole('alert')).toHaveText('녹음 실패 · 마이크 권한과 장치 확인');
  expect(f.calls.every(c=>c.method==='GET')).toBeTruthy();
});

test('voice library preserves transcript text and fits narrow screens while active controls lock',async({page})=>{
  const f=await fixture(page,{voices:[ready],selection:choice});
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveCount(0);
  await page.getByRole('button',{name:'대사 수정',exact:true}).click();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveValue(ready.transcript);
  await page.getByText('새 목소리 등록',{exact:true}).click();
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await page.locator('.voice-library').screenshot({path:`test-results/voice-library-${width}.png`});
  }
  f.update({active:true,mode:'speaking',custom_voice_selection:choice,tts_model:'qwen-0.6b'});
  for(const name of ['녹음 시작','등록','대사 저장','선택됨','기본 목소리로 복귀','삭제'])await expect(page.getByRole('button',{name,exact:true})).toBeDisabled();
  await expect(page.getByRole('combobox',{name:'음성 모델',exact:true})).toBeDisabled();
  f.update({active:false,mode:'idle'});await expect(page.getByRole('button',{name:'삭제',exact:true})).toBeEnabled();
  f.disconnect();await expect(page.getByRole('button',{name:'녹음 시작',exact:true})).toBeDisabled();
});

test('voice library distinguishes latest transcript revision from selected immutable revision',async({page})=>{
  const f=await fixture(page,{voices:[{...ready,revision:2,transcript:'새 버전의 합성 대사'}],selection:choice});
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'대사 수정',exact:true}).click();
  await expect(page.getByRole('article',{name:'등록 목소리 시험 목소리'})).toContainText('버전 2 · 현재 선택 버전 1');
  await page.getByRole('button',{name:'이 목소리로 재생',exact:true}).click();
  expect(JSON.parse(f.calls.find(c=>c.method==='PUT').body)).toEqual({...choice,revision:2});
  await expect(page.getByRole('article',{name:'등록 목소리 시험 목소리'})).toContainText('버전 2 · 현재 선택 버전 2');
});

test('voice library shows detected input language and preserves Japanese transcript with legacy compatibility',async({page})=>{
  const original='こんにちは。\n今日は音声登録の確認です。';
  const japanese={...ready,detected_language:'ja',transcript:original};
  const f=await fixture(page,{voices:[japanese]});
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'대사 수정',exact:true}).click();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  const language=page.getByTestId('detected-language');
  await expect(language).toHaveText('감지 언어 · 일본어');
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveValue(original);
  await expect(page.locator('.voice-library')).toContainText('언어 자동 감지 · 원문 대사 확인');
  for(const [code,label] of [['ko','한국어'],['en','영어'],['cy','cy'],[null,null],[undefined,null],['ja\n',null]]){
    const row={...japanese};if(code===undefined)delete row.detected_language;else row.detected_language=code;
    f.rows([row]);await page.getByRole('button',{name:'목록 새로고침',exact:true}).click();
    if(label)await expect(language).toHaveText('감지 언어 · '+label);else await expect(language).toHaveCount(0);
    await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveValue(original);
  }
  const edited='こんにちは。\n音声登録の確認をしています。';
  await page.getByLabel('시험 목소리 대사 확인').fill(edited);
  await page.getByRole('button',{name:'대사 저장',exact:true}).click();
  await expect(page.getByRole('button',{name:'대사 저장',exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'대사 수정',exact:true}).click();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveValue(edited);
  expect(JSON.parse(f.calls.find(c=>c.method==='PATCH').body)).toEqual({transcript:edited});
  await expect(page.getByRole('combobox',{name:'출력 언어',exact:true})).toHaveCount(0);
  expect(f.commands).toEqual([]);
});

test('saved voices do not poll or resave and delete needs confirmation without changing selection',async({page})=>{
  const f=await fixture(page,{voices:[ready],selection:choice,clock:true});
  await expect(page.getByTestId('voice-model-settings')).toContainText('등록 목소리는 Qwen 전용');
  await expect(page.getByTestId('voice-model-settings')).toContainText('CosyVoice 사용: 목소리 등록 → 기본 목소리로 복귀 후 선택');
  await expect(page.getByLabel('음성 모델',{exact:true}).locator('option[value="cosyvoice"]')).toBeDisabled();
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByRole('button',{name:'선택됨',exact:true})).toBeVisible();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveCount(0);
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await page.locator('.voice-library').screenshot({path:`test-results/saved-voices-${width}.png`});
  }
  for(let n=0;n<5;n++){f.update({});await page.clock.runFor(1000);}
  expect(f.calls.map(c=>c.method)).toEqual(['GET']);
  await page.getByRole('button',{name:'삭제',exact:true}).click();
  await expect(page.getByText('등록 음성과 대사를 삭제합니다. 선택 중인 목소리를 삭제하면 기본 목소리로 돌아갑니다.',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'취소',exact:true}).click();
  expect(f.calls.map(c=>c.method)).toEqual(['GET']);
  await expect(page.getByRole('button',{name:'선택됨',exact:true})).toBeVisible();
});

test('upload is single flight and a failed upload keeps the file for explicit retry',async({page})=>{
  const f=await fixture(page);
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByText('새 목소리 등록',{exact:true}).click();
  await page.getByLabel('목소리 이름',{exact:true}).fill('재시도 시험');
  await page.getByLabel('음성 파일',{exact:true}).setInputFiles({name:'synthetic.wav',mimeType:'audio/wav',buffer:wav()});
  let held;
  f.intercept(async(route,req)=>{if(req.method()==='POST'){held=route;return true;}return false;});
  await page.getByRole('button',{name:'등록',exact:true}).evaluate(el=>{el.click();el.click();});
  await expect(page.getByRole('button',{name:'업로드 중',exact:true})).toBeDisabled();
  await expect.poll(()=>f.calls.filter(c=>c.method==='POST').length).toBe(1);
  await held.fulfill({status:503,json:{error:'voice_service_unavailable'}});
  await expect(page.getByRole('alert')).toHaveText('음성 등록 서버 연결 실패');
  await expect(page.getByRole('button',{name:'등록',exact:true})).toBeEnabled();
  await expect(page.getByLabel('등록 전 음성 미리듣기')).toBeVisible();
  f.intercept(null);
  await page.getByRole('button',{name:'등록',exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  expect(f.calls.filter(c=>c.method==='POST')).toHaveLength(2);
  expect(f.calls.filter(c=>c.method==='PUT')).toHaveLength(0);
});

test('save and deletion failures keep saved data editable for explicit retry',async({page})=>{
  const f=await fixture(page,{voices:[ready],selection:choice});
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'대사 수정',exact:true}).click();
  await page.getByLabel('시험 목소리 대사 확인').fill('재시도할 합성 대사');
  f.intercept(async(route,req)=>{if(['PATCH','DELETE'].includes(req.method())){await route.fulfill({status:503,json:{error:'voice_service_unavailable'}});return true;}return false;});
  await page.getByRole('button',{name:'대사 저장',exact:true}).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveValue('재시도할 합성 대사');
  await page.getByRole('button',{name:'삭제',exact:true}).click();
  await page.getByRole('button',{name:'목소리 삭제',exact:true}).click();
  await expect(page.getByRole('button',{name:'목소리 삭제',exact:true})).toBeEnabled();
  await expect(page.getByRole('article',{name:'등록 목소리 시험 목소리'})).toContainText('현재 선택 버전 1');
  f.intercept(null);
  await page.getByRole('button',{name:'대사 저장',exact:true}).click();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveCount(0);
  await expect(page.getByRole('article',{name:'등록 목소리 시험 목소리'})).toContainText('버전 2 · 현재 선택 버전 1');
  expect(f.calls.filter(c=>c.method==='PUT')).toHaveLength(0);
});

test('processing polling is bounded and manual refresh does not upload again',async({page})=>{
  const f=await fixture(page,{voices:[{...ready,status:'processing',transcript:'',revision:0}],clock:true});
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  for(let n=0;n<30;n++){
    f.update({});await page.clock.runFor(2000);
    await expect.poll(()=>f.calls.filter(c=>c.method==='GET').length).toBe(n+2);
    await page.waitForTimeout(30);
  }
  await expect(page.getByText(/자동 상태 확인 중지/)).toBeVisible();
  expect(f.calls.filter(c=>c.method==='GET')).toHaveLength(31);
  for(let n=0;n<5;n++){f.update({});await page.clock.runFor(1000);}
  expect(f.calls).toHaveLength(31);
  f.rows([ready]);await page.getByRole('button',{name:'목록 새로고침',exact:true}).click();
  await expect(page.getByText('저장 완료',{exact:true})).toBeVisible();
  expect(f.calls).toHaveLength(32);
  expect(f.calls.every(c=>c.method==='GET')).toBeTruthy();
});

test('three failed status polls pause and reopening after aborted load does not leave controls locked',async({page})=>{
  const f=await fixture(page,{voices:[{...ready,status:'processing',transcript:'',revision:0}]});
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  f.intercept(async(route,req)=>{if(req.method()==='GET'){await route.fulfill({status:503,json:{error:'voice_service_unavailable'}});return true;}return false;});
  await expect(page.getByText(/자동 상태 확인 중지/)).toBeVisible({timeout:10000});
  expect(f.calls.filter(c=>c.method==='GET')).toHaveLength(4);
  let held;
  f.intercept(async(route,req)=>{if(req.method()==='GET'){held=route;return true;}return false;});
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('목록 불러오는 중',{exact:true})).toBeVisible();
  await expect.poll(()=>!!held).toBeTruthy();
  await page.getByText('목소리 등록',{exact:true}).click();
  f.intercept(null);f.rows([ready]);
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByRole('button',{name:'대사 수정',exact:true})).toBeEnabled();
  await expect(page.getByText('목록 불러오는 중',{exact:true})).toHaveCount(0);
});

test('a transient processing GET failure retries without duplicate registration',async({page})=>{
  const f=await fixture(page,{voices:[{...ready,status:'processing',transcript:'',revision:0}]});
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  let failed=false;
  f.intercept(async(route,req)=>{
    if(req.method()==='GET'&&!failed){failed=true;await route.fulfill({status:503,json:{error:'voice_service_unavailable'}});return true;}
    return false;
  });
  await expect(page.getByRole('alert')).toContainText('상태 확인 자동 재시도 1/3');
  f.rows([ready]);
  await expect(page.getByText('저장 완료',{exact:true})).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(f.calls.map(c=>c.method)).toEqual(['GET','GET','GET']);
});

test('conversation start and unmount cancel pending polling reads',async({page})=>{
  const f=await fixture(page,{voices:[{...ready,status:'processing',transcript:'',revision:0}],clock:true});
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  f.update({active:true,mode:'speaking'});
  await expect(page.getByRole('button',{name:'목록 새로고침',exact:true})).toBeDisabled();
  for(let n=0;n<5;n++){f.update({});await page.clock.runFor(1000);}
  expect(f.calls).toHaveLength(1);
  let held;
  f.intercept(async(route,req)=>{if(req.method()==='GET'){held=route;return true;}return false;});
  f.update({active:false,mode:'idle'});
  await expect.poll(()=>!!held).toBeTruthy();
  await page.goto('about:blank');
  await held.fulfill({json:{voices:[ready],selection:null}}).catch(()=>{});
  expect(f.calls).toHaveLength(2);
  expect(f.commands).toEqual([]);
});

test('late polling response cannot overwrite an explicit voice selection',async({page})=>{
  const pending={...ready,voice_id:'b'.repeat(32),name:'처리 시험',status:'processing',transcript:'',revision:0};
  const f=await fixture(page,{voices:[ready,pending]});
  await page.getByText('목소리 등록',{exact:true}).click();
  await expect(page.getByText('전사 중',{exact:true})).toBeVisible();
  let held;
  f.intercept(async(route,req)=>{if(req.method()==='GET'){held=route;return true;}return false;});
  await expect.poll(()=>!!held).toBeTruthy();
  await page.getByRole('button',{name:'이 목소리로 재생',exact:true}).click();
  await expect(page.getByRole('button',{name:'선택됨',exact:true})).toBeVisible();
  f.intercept(null);f.rows([ready]);
  await held.fulfill({json:{voices:[ready],selection:null}}).catch(()=>{});
  await expect(page.getByRole('button',{name:'선택됨',exact:true})).toBeVisible();
  expect(f.calls.filter(c=>c.method==='PUT')).toHaveLength(1);
});

test('successful transcript save stays complete if the selection recheck fails',async({page})=>{
  const f=await fixture(page,{voices:[ready],selection:choice});
  await page.getByText('목소리 등록',{exact:true}).click();
  await page.getByRole('button',{name:'대사 수정',exact:true}).click();
  await page.getByLabel('시험 목소리 대사 확인').fill('저장이 끝난 합성 대사');
  f.intercept(async(route,req)=>{if(req.method()==='GET'){await route.fulfill({status:503,json:{error:'voice_service_unavailable'}});return true;}return false;});
  await page.getByRole('button',{name:'대사 저장',exact:true}).click();
  await expect(page.getByLabel('시험 목소리 대사 확인')).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveText('대사 저장 완료 · 목록 새로고침으로 선택 상태를 확인해 주세요.');
  await expect(page.getByRole('article',{name:'등록 목소리 시험 목소리'})).toContainText('버전 2 · 현재 선택 버전 1');
  f.intercept(null);
  await page.getByRole('button',{name:'목록 새로고침',exact:true}).click();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(f.calls.filter(c=>c.method==='PATCH')).toHaveLength(1);
  expect(f.calls.filter(c=>c.method==='PUT')).toHaveLength(0);
});
