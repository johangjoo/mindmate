import {test,expect} from '@playwright/test';

const points=[[.5,.88],[.4,.75],[.3,.65],[.22,.57],[.15,.48],[.38,.6],[.35,.43],[.34,.28],[.34,.14],[.5,.57],[.5,.37],[.5,.21],[.5,.08],[.61,.6],[.63,.42],[.64,.28],[.64,.16],[.71,.66],[.75,.52],[.78,.41],[.8,.31]].map(([x,y])=>({x,y,z:0}));
async function fixture(page,overrides={}) {
  await page.clock.install();
  const jpeg=await page.evaluate(()=>{const c=document.createElement('canvas');c.width=640;c.height=480;const x=c.getContext('2d');x.fillStyle='#324c43';x.fillRect(0,0,640,480);x.fillStyle='#527064';x.fillRect(0,330,640,150);return c.toDataURL('image/jpeg').split(',')[1];});
  let state={type:'state',diagnostic:true,config_ready:true,mode:'idle',active:false,pir:false,scene:'rest',camera_mode:'hand',camera_test_mode:'hand',camera_source:'real',camera_status:'ready',camera_hand_enabled:true,camera_hand_ack:true,camera_hand_epoch:7,camera_preview:true,camera_can_analyze:false,
    analysis_schema:4,analysis_variant:'j',analysis_frame_count:3,analysis_measurements:{},analysis_collection:{id:null,count:0,seconds:0,offsets_s:[]},analysis_auto:false,analysis_phase:'hand',analysis_draining:false,analyzing:false,analysis_result:null,analysis_error:'',analysis_test:null,
    analysis_recording:{path:null,count:0,error:'',pending_count:0},metrics:{},logs:[],transcripts:[],devices:[],...overrides};
  let socket,connected=true,serial=100,changes={},empty=false,provider=null,calls=0,inflight=0,maxInflight=0;
  const commands=[];
  const sample=()=>({jpeg,captured_at:serial++,timestamp:1700000000+serial,age_s:.05,hand_diagnostics:{mode_id:state.camera_hand_epoch,width:640,height:480,landmarks:points,candidate:true,latched:false,hold_s:.6,hold_target_s:1,stop_count:0,last_stop_at:null,reason:'손바닥 정면 · 네 손가락 펼침',processing_ms:11,...changes}});
  await page.route('**/api/hand-preview',async route=>{
    calls++;inflight++;maxInflight=Math.max(maxInflight,inflight);
    try{const data=provider?await provider():empty?null:sample();await route.fulfill(data?{status:200,contentType:'application/json',body:JSON.stringify(data)}:{status:204});}catch{}finally{inflight--;}
  });
  await page.route('**/api/camera.jpg*',route=>route.fulfill({status:200,contentType:'image/jpeg',body:Buffer.from(jpeg,'base64')}));
  await page.routeWebSocket('**/ws',ws=>{socket=ws;if(connected)ws.send(JSON.stringify(state));ws.onMessage(raw=>commands.push(JSON.parse(raw)));const heartbeat=setInterval(()=>{if(connected)ws.send(JSON.stringify(state));},300);ws.onClose(()=>clearInterval(heartbeat));});
  await page.goto('/');await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return {commands,sample,get calls(){return calls;},get maxInflight(){return maxInflight;},
    set changes(value){changes=value;},set empty(value){empty=value;},set provider(value){provider=value;},
    disconnect(){connected=false;socket.close();},update(value){state={...state,...value};socket.send(JSON.stringify(state));}};
}

test('standalone palm preview bundles image with21joints and real hold without voice',async({page})=>{
  const f=await fixture(page);
  await expect(page.getByRole('region',{name:'사진 분석'})).toHaveCount(0);
  await expect(page.getByTestId('hand-frame')).toBeVisible();
  await expect(page.getByTestId('hand-landmarks').locator('circle')).toHaveCount(21);
  await expect(page.getByTestId('hand-landmarks').locator('line')).toHaveCount(21);
  await expect(page.getByTestId('hand-hold-time')).toHaveText('0.6 / 1.0초');
  await expect(page.getByTestId('hand-reason')).toHaveText('손바닥 정면 · 네 손가락 펼침');
  await expect(page.getByRole('button',{name:/손바닥 STOP/})).toHaveCount(0);
  expect(f.commands).toEqual([]);
  const geometry=await page.getByTestId('hand-frame').evaluate(svg=>({viewBox:svg.getAttribute('viewBox'),image:svg.querySelector('image').getAttribute('href'),first:svg.querySelector('circle').getAttribute('cx'),transform:getComputedStyle(svg).transform}));
  expect(geometry.viewBox).toBe('0 0 640 480');expect(geometry.image).toMatch(/^data:image\/jpeg;base64,/);expect(geometry.first).toBe('320');expect(geometry.transform).toBe('none');
  f.changes={latched:true,hold_s:1,stop_count:1};
  await expect(page.getByTestId('hand-detection')).toHaveText('STOP 감지');
  await expect(page.getByTestId('hand-stop-count')).toHaveText('1');
  await expect(page.getByTestId('hand-release')).toHaveText('손을 내린 뒤 다시 보여 주세요.');
  f.changes={candidate:false,latched:false,landmarks:[],hold_s:0,stop_count:1,reason:'인식된 손 없음'};
  await expect(page.getByTestId('hand-detection')).toHaveText('손 없음');
  await expect(page.getByTestId('hand-landmarks')).toHaveCount(0);
  await expect(page.getByTestId('hand-stop-count')).toHaveText('1');
});

test('cameraoff selector sends onlymodecommand and VLM orconversation locks selection',async({page})=>{
  const f=await fixture(page,{camera_source:'simulated',camera_mode:'scene',camera_test_mode:'scene',camera_hand_enabled:false,camera_hand_ack:false,analysis_phase:'off'});
  const group=page.getByRole('group',{name:'카메라 시험 모드'});
  await group.getByRole('button',{name:'손바닥 테스트',exact:true}).click();
  expect(f.commands).toEqual([{type:'camera_test_mode',mode:'hand'}]);
  f.update({camera_test_mode:'hand',camera_mode:'hand'});
  await expect(page.getByRole('region',{name:'손바닥 인식 시험'})).toBeVisible();
  await expect(page.getByRole('region',{name:'사진 분석'})).toHaveCount(0);
  await expect(page.getByText('카메라를 켜 주세요.',{exact:true})).toBeVisible();
  expect(f.calls).toBe(0);
  await expect(page.getByRole('button',{name:'횟수 초기화',exact:true})).toBeDisabled();
  for(const change of [{analysis_test:{status:'collecting'}},{analysis_test:null,analyzing:true},{analyzing:false,analysis_draining:true},{analysis_draining:false,active:true,mode:'listening'}]){
    f.update(change);await expect(group.getByRole('button',{name:'상황 판단',exact:true})).toBeDisabled();await expect(group.getByRole('button',{name:'손바닥 테스트',exact:true})).toBeDisabled();
  }
  await expect(page.getByRole('button',{name:/손바닥 STOP/})).toBeEnabled();
  await expect(page.getByRole('button',{name:'횟수 초기화',exact:true})).toHaveCount(0);
});

test('voiceoverrides scene then returns to priorselection and keeps manualSTOP',async({page})=>{
  const f=await fixture(page,{camera_test_mode:'scene',camera_mode:'scene',camera_hand_enabled:false,camera_hand_ack:false,analysis_phase:'paused'});
  await expect(page.getByRole('region',{name:'사진 분석'})).toBeVisible();expect(f.calls).toBe(0);
  f.update({active:true,mode:'speaking',camera_mode:'hand',camera_hand_epoch:8,camera_hand_enabled:true,camera_hand_ack:true,analysis_phase:'conversation'});
  await expect(page.getByRole('region',{name:'사진 분석'})).toHaveCount(0);
  await expect(page.getByTestId('hand-frame')).toBeVisible();
  await expect(page.getByText('대화 종료 후 상황 판단으로 복귀',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:/손바닥 STOP/}).click();expect(f.commands).toEqual([{type:'stop'}]);
  f.update({active:false,mode:'idle',camera_mode:'scene',camera_hand_epoch:9,camera_hand_enabled:false,camera_hand_ack:false,analysis_phase:'paused'});
  await expect(page.getByTestId('hand-frame')).toHaveCount(0);await expect(page.getByRole('region',{name:'사진 분석'})).toBeVisible();
  f.update({camera_test_mode:'hand',camera_mode:'hand',camera_hand_epoch:10,camera_hand_enabled:true,camera_hand_ack:true});
  await expect(page.getByTestId('hand-frame')).toBeVisible();
  f.update({active:true,mode:'listening',camera_hand_epoch:11});
  await expect(page.getByText('대화 종료 후 손바닥 테스트로 복귀',{exact:true})).toBeVisible();
  f.update({active:false,mode:'idle',camera_hand_epoch:12});
  await expect(page.getByTestId('hand-frame')).toBeVisible();await expect(page.getByRole('button',{name:/손바닥 STOP/})).toHaveCount(0);
});

test('204,wrong epoch,stale,error anddisconnect clear image plus positive feedback',async({page})=>{
  const f=await fixture(page);f.changes={latched:true,hold_s:1,stop_count:3};
  await expect(page.getByTestId('hand-stop-count')).toHaveText('3');
  f.empty=true;
  await expect(page.getByTestId('hand-frame')).toHaveCount(0);await expect(page.getByTestId('hand-stop-count')).toHaveText('—');await expect(page.getByTestId('hand-detection')).not.toHaveText('STOP 감지');await expect(page.getByTestId('hand-reason')).toHaveCount(0);
  f.empty=false;f.changes={mode_id:6,latched:true,stop_count:99};
  await page.clock.runFor(500);await expect(page.getByTestId('hand-frame')).toHaveCount(0);
  f.provider=()=>({...f.sample(),age_s:3});await page.clock.runFor(500);await expect(page.getByTestId('hand-frame')).toHaveCount(0);
  f.provider=null;f.changes={latched:true,hold_s:1,stop_count:2};await expect(page.getByTestId('hand-stop-count')).toHaveText('2');
  f.update({camera_status:'stale'});await expect(page.getByTestId('hand-frame')).toHaveCount(0);await expect(page.getByTestId('hand-detection')).not.toHaveText('STOP 감지');
  f.update({camera_status:'ready'});await expect(page.getByTestId('hand-frame')).toBeVisible();
  f.update({camera_status:'error'});await expect(page.getByTestId('hand-frame')).toHaveCount(0);await expect(page.locator('.hand-status')).toHaveText('손 감지 연결 실패');
  f.update({camera_status:'ready'});await expect(page.getByTestId('hand-frame')).toBeVisible();f.disconnect();await expect(page.getByTestId('hand-frame')).toHaveCount(0);await expect(page.getByTestId('hand-stop-count')).toHaveText('—');
});

test('reset waitsfornew epoch and lateoldresponse never reappears',async({page})=>{
  const f=await fixture(page);f.changes={stop_count:4};await expect(page.getByTestId('hand-stop-count')).toHaveText('4');
  await page.getByRole('button',{name:'횟수 초기화',exact:true}).click();
  expect(f.commands).toEqual([{type:'reset_hand_test'}]);await expect(page.getByTestId('hand-frame')).toHaveCount(0);await expect(page.getByRole('button',{name:'횟수 초기화',exact:true})).toBeDisabled();
  f.changes={mode_id:7,stop_count:4};f.update({camera_hand_epoch:8});await page.clock.runFor(500);await expect(page.getByTestId('hand-frame')).toHaveCount(0);
  f.changes={mode_id:8,stop_count:0};await expect(page.getByTestId('hand-stop-count')).toHaveText('0');await expect(page.getByRole('button',{name:'횟수 초기화',exact:true})).toBeEnabled();
});

test('polling stays singleflight and frozen captureexpires evenon repeatedresponses',async({page})=>{
  const f=await fixture(page);await expect(page.getByTestId('hand-frame')).toBeVisible();
  let release;const gate=new Promise(resolve=>release=resolve);f.provider=()=>gate;
  const before=f.calls;await expect.poll(()=>f.calls).toBeGreaterThan(before);
  await page.clock.runFor(700);expect(f.maxInflight).toBe(1);
  const frozen={...f.sample(),captured_at:10000};release(frozen);f.provider=()=>frozen;
  await expect(page.getByTestId('hand-frame')).toBeVisible();
  await page.clock.runFor(2200);
  await expect(page.getByTestId('hand-frame')).toHaveCount(0);
  await expect(page.getByTestId('hand-detection')).not.toHaveText('STOP 감지');
  f.provider=null;await expect(page.getByTestId('hand-frame')).toHaveCount(0); // Older captures cannot replace the frozen later one.
});

for(const width of [1280,390,320])test('handpreview andfeedback fit'+width,async({page})=>{
  await page.setViewportSize({width,height:1000});const f=await fixture(page);f.changes={latched:true,hold_s:1,stop_count:2};
  await expect(page.getByTestId('hand-stop-count')).toHaveText('2');await expect(page.getByTestId('hand-landmarks').locator('circle')).toHaveCount(21);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.locator('.camera-panel').screenshot({path:`test-results/hand-panel-${width}.png`});
  await page.screenshot({path:`test-results/hand-full-${width}.png`,fullPage:true});
});
