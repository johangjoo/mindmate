import {test,expect} from '@playwright/test';
const observation={variant:'j',valid:true,error:null,generation_s:12.2,server_s:31,now:'책을 읽고 있는 것으로 보임',past:'표시하지 않는 이전 관찰',allowed:false};
const collection=(id,count)=>({id,count,seconds:Math.max(0,(count-1)*5),offsets_s:[0,5,10].slice(0,count)});
const finished=(changes={})=>({run_id:'run-1',number:1,variant:'j',scenario:'독서',status:'completed',collection_s:10.2,roundtrip_s:32.2,total_s:42.4,frame_count:3,accuracy:'unrated',verdict_accuracy:'unrated',notes:'',saved:true,
  judgement_schema:2,policy:'jhj',frequency:'frequent',required:1,policy_epoch:1,policy_round:1,streak:0,condition_met:false,score:null,threshold:null,effective_allowed:null,...changes});
const journal={path:'outputs/test-runs/synthetic-session.jsonl',session_id:'session-1',count:1,error:'',pending_count:0};
const judgement=(changes={})=>({schema:2,judgement_schema:2,policy:'jhj',frequency:'frequent',required:1,policy_epoch:1,policy_round:0,streak:0,condition_met:false,score:null,threshold:null,effective_allowed:null,recent:[],action_ready:false,action_gate_reason:'최신 관측 필요',...changes});
const thresholds={frequent:.55,occasional:.70,when_needed:.85};
const ysiJudgement=(changes={})=>judgement({policy:'ysi',required:1,threshold:thresholds[changes.frequency||'frequent'],...changes});
const ysiRow=(changes={})=>({judgement_schema:2,policy:'ysi',frequency:'frequent',required:1,policy_epoch:1,policy_round:1,streak:1,condition_met:true,
  score:.55,threshold:thresholds[changes.frequency||'frequent'],effective_allowed:true,run_id:'ysi-1',number:1,ended_at:'2026-12-01T01:02:03+00:00',raw_verdict:'allowed',error:null,...changes});
const ysiCase=({variant='v3',frequency='frequent',score=.55,effective_allowed=true,rawAllowed=true,rawDecision='WAIT'}={})=>{
  const row=ysiRow({frequency,score,effective_allowed,streak:effective_allowed?1:0,condition_met:effective_allowed===true,raw_verdict:rawAllowed?'allowed':'disallowed'});
  return {analysis_variant:variant,analysis_frame_count:3,analysis_collection:collection(null,0),analysis_phase:'paused',analysis_error:'',analysis_draining:false,analyzing:false,
    analysis_judgement:ysiJudgement({...row,schema:2,recent:[row],action_ready:effective_allowed===true}),
    analysis_result:{...observation,variant,allowed:rawAllowed,prediction:{decision:rawDecision,score},now:'  Phone visible.\n원문 그대로  '},
    analysis_test:finished({...row,variant}),analysis_measurements:{[variant]:{...row,variant,valid:true,allowed:rawAllowed,total_s:15,roundtrip_s:5}}};
};

test('final judgement uses consecutive policy and current freshness below the history',async({page})=>{
  const f=await fixture(page);
  const final=page.getByTestId('judgement-final');
  await expect(final).toHaveText('판정 대기');
  for(const [frequency,required] of [['frequent',1],['occasional',2],['when_needed',3]]){
    for(let streak=1;streak<=required;streak++){
      const recent=Array.from({length:streak},(_,i)=>({run_id:'r'+i,number:i+1,raw_verdict:'allowed',ended_at:'2026-11-29T01:02:03+00:00'}));
      const ready=streak===required;
      f.update({analysis_test:finished(),analysis_result:{...observation,allowed:true},
        analysis_judgement:judgement({frequency,required,streak,recent,condition_met:ready,action_ready:ready})});
      await expect(final).toHaveText(ready?'말 걸기 가능':'말 걸기 불가');
      await expect(page.getByTestId('scene-verdict')).toHaveText('가능');
      if(ready){
        f.update({analysis_judgement:judgement({frequency,required,streak,recent,condition_met:true,action_ready:false})});
        await expect(final).toHaveText('말 걸기 불가');
      }
    }
  }
  const history=page.getByRole('list',{name:'최근 3회 판정'});
  expect(await history.evaluate((el)=>!!(el.compareDocumentPosition(document.querySelector('[data-testid="judgement-final"]'))&Node.DOCUMENT_POSITION_FOLLOWING))).toBeTruthy();
  for(const raw_verdict of ['disallowed','unknown','error']){
    f.update({analysis_judgement:judgement({recent:[{run_id:raw_verdict,number:4,raw_verdict,ended_at:'2026-11-29T01:02:03+00:00'}]})});
    await expect(final).toHaveText('말 걸기 불가');
  }
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await expect(final).toBeVisible();
  }
  expect(f.commands).toEqual([]);
});

test('final judgement never keeps permission during work reset cancellation or disconnect',async({page})=>{
  const recent=[{run_id:'r1',number:1,raw_verdict:'allowed',ended_at:'2026-11-29T01:02:03+00:00'}];
  const ready=judgement({recent,streak:1,condition_met:true,action_ready:true});
  const f=await fixture(page,{analysis_judgement:ready,analysis_test:finished()});
  const final=page.getByTestId('judgement-final');
  await expect(final).toHaveText('말 걸기 가능');
  for(const changes of [
    {analysis_phase:'collecting',analysis_test:finished({status:'collecting'})},
    {analysis_phase:'server',analysis_test:finished({status:'running'}),analyzing:true},
    {analysis_phase:'draining',analysis_test:finished({status:'cancelled'}),analyzing:false,analysis_draining:true},
  ]){f.update(changes);await expect(final).toHaveText('판정 중');}
  f.update({analysis_phase:'paused',analysis_draining:false,analysis_judgement:judgement(),analysis_test:finished({status:'cancelled'})});
  await expect(final).toHaveText('판정 대기');
  f.update({analysis_judgement:judgement(),analysis_test:null});
  await expect(final).toHaveText('판정 대기');
  f.update({analysis_schema:3,analysis_judgement:ready});
  await expect(final).toHaveCount(0);
  f.update({analysis_schema:5,analysis_judgement:ready,analysis_test:finished()});
  await expect(final).toHaveText('말 걸기 가능');
  f.disconnect();
  await expect(final).toHaveCount(0);
  expect(f.commands).toEqual([]);
});
async function fixture(page,overrides={}) {
  await page.clock.install();
  let state={type:'state',diagnostic:true,config_ready:true,mode:'idle',active:false,pir:false,scene:'rest',camera_mode:'scene',camera_source:'real',camera_status:'ready',camera_hand_enabled:false,camera_hand_ack:false,camera_preview:false,camera_can_analyze:true,
    analysis_schema:5,analysis_server_target:'pc',analysis_local_available:true,analysis_variant:'j',analysis_frame_count:3,analysis_measurements:{},analysis_collection:collection(null,0),analysis_auto:false,analysis_phase:'paused',analysis_wait_s:0,analysis_draining:false,analyzing:false,analysis_result:null,analysis_error:'',analysis_stale:false,analysis_age_s:0,analysis_test:null,
    analysis_judgement:judgement(),analysis_recording:{path:null,session_id:'session-1',count:0,error:'',pending_count:0},metrics:{},logs:[],transcripts:[],devices:[],...overrides};
  let socket,connected=true;const commands=[];
  await page.routeWebSocket('**/ws',ws=>{socket=ws;if(connected)ws.send(JSON.stringify(state));ws.onMessage(raw=>commands.push(JSON.parse(raw)));
    const heartbeat=setInterval(()=>{if(connected)ws.send(JSON.stringify(state));},500);ws.onClose(()=>clearInterval(heartbeat));
  });
  await page.goto('/');await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return {commands,disconnect(){connected=false;socket.close();},reject(message){socket.send(JSON.stringify({type:'error',message}));},update(changes){state={...state,...changes};socket.send(JSON.stringify(state));}};
}
test('JHJ frequency selection stays manual and YSI option is enabled',async({page})=>{
  const f=await fixture(page);
  await expect(page.getByLabel('판정 방식',{exact:true})).toHaveValue('jhj');
  await expect(page.locator('option[value="ysi"]')).toBeEnabled();
  await expect(page.getByLabel('빈도',{exact:true})).toHaveValue('frequent');
  await expect(page.getByTestId('judgement-condition')).toHaveText('조건 대기 · 연속 0/1');
  for(const [frequency,required] of [['occasional',2],['when_needed',3],['frequent',1]]){
    await page.getByLabel('빈도',{exact:true}).selectOption(frequency);
    await expect(page.getByLabel('빈도',{exact:true})).toBeDisabled();
    expect(f.commands.at(-1)).toEqual({type:'analysis_judgement',policy:'jhj',frequency});
    f.update({analysis_judgement:judgement({frequency,required})});
    await expect(page.getByLabel('빈도',{exact:true})).toBeEnabled();
  }
  expect(f.commands).toHaveLength(3);
  expect(f.commands.every(c=>c.type==='analysis_judgement')).toBeTruthy();
});

test('policy and frequency changes require matching acknowledgement and compatible mode',async({page})=>{
  const f=await fixture(page,{analysis_variant:'v2_legacy'});
  const policy=page.getByLabel('판정 방식',{exact:true}),frequency=page.getByLabel('빈도',{exact:true});
  const modes=page.getByRole('group',{name:'측정 모드'}),start=page.getByRole('button',{name:'테스트 1회',exact:true});
  await page.getByLabel('실제 행동',{exact:true}).selectOption('휴식');
  await policy.selectOption('ysi');
  expect(f.commands).toEqual([{type:'analysis_judgement',policy:'ysi',frequency:'frequent'}]);
  await expect(policy).toBeDisabled();await expect(start).toBeDisabled();
  f.update({analysis_judgement:judgement()}); // Same frequency is not a policy acknowledgement.
  await expect(policy).toBeDisabled();
  f.update({analysis_judgement:ysiJudgement()}); // Policy acknowledged, mode still stale.
  await expect(start).toBeDisabled();await expect(policy).toBeDisabled();
  await expect(page.getByTestId('analysis-status')).toHaveText('측정 모드 확인 중');
  f.update({analysis_variant:'v3'});
  await expect(policy).toBeEnabled();await expect(start).toBeEnabled();
  await expect(modes.getByRole('button')).toHaveCount(2);
  await expect(modes.getByRole('button',{name:'V3',exact:true})).toHaveAttribute('aria-pressed','true');
  await expect(modes.getByRole('button',{name:'V3.5',exact:true})).toHaveAttribute('aria-pressed','false');
  await frequency.selectOption('occasional');
  expect(f.commands.at(-1)).toEqual({type:'analysis_judgement',policy:'ysi',frequency:'occasional'});
  f.update({analysis_variant:'v2_legacy',analysis_judgement:judgement({frequency:'occasional',required:2})});
  await expect(frequency).toBeDisabled();await expect(start).toBeDisabled();
  f.update({analysis_variant:'v3',analysis_judgement:ysiJudgement({frequency:'occasional'})});
  await expect(frequency).toBeEnabled();
  await policy.selectOption('jhj');
  expect(f.commands.at(-1)).toEqual({type:'analysis_judgement',policy:'jhj',frequency:'occasional'});
  f.update({analysis_variant:'v2_legacy',analysis_judgement:judgement({frequency:'occasional',required:2})});
  await expect(policy).toBeEnabled();await expect(modes.getByRole('button')).toHaveCount(4);
  await expect(modes.getByRole('button',{name:'V2 이전',exact:true})).toHaveAttribute('aria-pressed','true');
  expect(f.commands.every(command=>command.type==='analysis_judgement')).toBeTruthy();
});

test('YSI V3.5 waits for mode acknowledgement, runs once and keeps separate score rows',async({page})=>{
  const previous=ysiCase();
  const f=await fixture(page,previous);
  const v3=page.getByRole('button',{name:'V3',exact:true}),v35=page.getByRole('button',{name:'V3.5',exact:true});
  const start=page.getByRole('button',{name:'테스트 1회',exact:true});
  const frequency=page.getByLabel('빈도',{exact:true}),policy=page.getByLabel('판정 방식',{exact:true});
  await page.getByLabel('실제 행동',{exact:true}).selectOption('휴식');
  await v35.click();
  expect(f.commands).toEqual([{type:'analysis_variant',variant:'v3_5'}]);
  f.update(previous);
  for(const control of [start,v3,v35,frequency,policy])await expect(control).toBeDisabled();
  f.update({analysis_variant:'v3_5',analysis_judgement:ysiJudgement({policy_epoch:2}),analysis_result:null,analysis_test:null});
  await expect(v35).toHaveAttribute('aria-pressed','true');
  await expect(start).toBeEnabled();
  await expect(page.getByTestId('photo-count')).toHaveText('0/3');
  await expect(page.getByLabel('사진 선택 간격').locator('span')).toHaveText(['0초','5초','10초']);
  await expect(page.getByTestId('judgement-final')).toHaveText('판정 대기');
  await expect(page.getByTestId('measurement-v3_5')).toHaveText('V3.5———');
  await expect(page.getByTestId('measurement-v3')).toContainText('가능');
  await start.click();
  expect(f.commands).toEqual([{type:'analysis_variant',variant:'v3_5'},{type:'analyze',scenario:'휴식'}]);
  const current=ysiCase({variant:'v3_5',score:.5499,effective_allowed:false});
  current.analysis_test={...current.analysis_test,run_id:'ysi-2',number:2,scenario:'휴식',policy_epoch:2};
  current.analysis_judgement={...current.analysis_judgement,policy_epoch:2};
  current.analysis_measurements={...previous.analysis_measurements,...current.analysis_measurements};
  for(const [phase,status] of [['collecting','collecting'],['server','running'],['draining','cancelled']]){
    f.update({analysis_phase:phase,analysis_test:{...current.analysis_test,status},analyzing:phase==='server',analysis_draining:phase==='draining'});
    for(const control of [start,v3,v35,frequency,policy])await expect(control).toBeDisabled();
  }
  f.update(current);
  await expect(page.getByTestId('result-mode')).toHaveText('V3.5 사진 분석 결과');
  await expect(page.getByTestId('test-summary')).toContainText('2회차 · V3.5 · 휴식 · 완료');
  await expect(page.getByTestId('ysi-photo-score')).toHaveText('점수 0.5499 · 기준 0.55');
  await expect(page.getByTestId('scene-verdict')).toHaveText('불가');
  await expect(page.getByTestId('measurement-v3_5').locator('td').last()).toHaveText('불가자주점수 0.5499기준 0.55');
  await expect(page.getByTestId('measurement-v3').locator('td').last()).toHaveText('가능자주점수 0.55기준 0.55');
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await expect(v35).toBeVisible();
  }
  await v3.click();f.reject('모드 전환 거부');
  await expect(v35).toBeEnabled();await expect(v35).toHaveAttribute('aria-pressed','true');
  expect(f.commands.filter(c=>c.type==='analyze')).toHaveLength(1);
});

test('V3.5 cannot use a V3 result, a V3 score record or a JHJ policy',async({page})=>{
  const current=ysiCase({variant:'v3_5',frequency:'when_needed',score:.85});
  const old=ysiCase({frequency:'when_needed',score:.85});
  const f=await fixture(page,current);
  await expect(page.getByTestId('scene-verdict')).toHaveText('가능');
  f.update({analysis_test:old.analysis_test,analysis_measurements:{v3_5:old.analysis_measurements.v3}});
  await expect(page.getByTestId('scene-verdict')).toHaveText('판단불가');
  await expect(page.getByTestId('measurement-v3_5')).toHaveText('V3.5———');
  f.update({analysis_result:old.analysis_result});
  await expect(page.getByTestId('photo-result')).toHaveCount(0);
  f.update({...current,analysis_judgement:judgement()});
  await expect(page.getByTestId('analysis-status')).toHaveText('측정 모드 확인 중');
  await expect(page.getByTestId('judgement-final')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeDisabled();
  expect(f.commands).toEqual([]);
});

test('YSI uses effective verdict at each score threshold including raw WAIT and preserves observations',async({page})=>{
  const f=await fixture(page,ysiCase());
  const original='  Phone visible.\n원문 그대로  ';
  for(const [frequency,below,threshold] of [['frequent',.5499,.55],['occasional',.69,.70],['when_needed',.84,.85]]){
    for(const [score,allowed] of [[below,false],[threshold,true]]){
      f.update(ysiCase({frequency,score,effective_allowed:allowed,rawAllowed:true,rawDecision:'WAIT'}));
      await expect(page.getByTestId('scene-verdict')).toHaveText(allowed?'가능':'불가');
      await expect(page.getByTestId('measurement-v3').locator('td').last()).toContainText(allowed?'가능':'불가');
      await expect(page.getByRole('list',{name:'최근 3회 판정'})).toContainText('1회차 · '+(allowed?'가능':'불가'));
      await expect(page.getByTestId('judgement-final')).toHaveText(allowed?'말 걸기 가능':'말 걸기 불가');
      await expect(page.getByTestId('ysi-photo-score')).toContainText('기준 '+threshold.toFixed(2));
      expect(await page.getByTestId('observed-action').textContent()).toBe(original);
    }
  }
  f.update(ysiCase({score:.99,effective_allowed:false,rawAllowed:false}));
  await expect(page.getByTestId('scene-verdict')).toHaveText('불가');
  await expect(page.getByTestId('measurement-v3').locator('td').last()).toContainText('불가');
  f.update(ysiCase({score:.5499,effective_allowed:false}));
  await expect(page.getByTestId('ysi-photo-score')).toHaveText('점수 0.5499 · 기준 0.55');
  await expect(page.getByRole('region',{name:'사진 분석'})).not.toContainText('신뢰도');
  expect(f.commands).toEqual([]);
});

test('YSI measurement keeps the saved frequency and threshold after settings change',async({page})=>{
  const state=ysiCase({frequency:'frequent',score:.55});
  const f=await fixture(page,state);
  await page.getByLabel('빈도',{exact:true}).selectOption('when_needed');
  expect(f.commands).toEqual([{type:'analysis_judgement',policy:'ysi',frequency:'when_needed'}]);
  f.update({analysis_judgement:ysiJudgement({frequency:'when_needed',policy_epoch:2}),analysis_result:null});
  await expect(page.getByLabel('빈도',{exact:true})).toBeEnabled();
  await expect(page.getByTestId('judgement-condition')).toHaveText('조건 대기 · 점수 — / 기준 0.85');
  await expect(page.getByTestId('measurement-v3').locator('td').last()).toHaveText('가능자주점수 0.55기준 0.55');
  await expect(page.getByTestId('measurement-v3')).not.toContainText('0.85');
  f.update({analysis_variant:'j',analysis_judgement:judgement({frequency:'when_needed',required:3,policy_epoch:3})});
  await expect(page.getByTestId('measurement-v3').locator('td').last()).toHaveText('가능자주점수 0.55기준 0.55');
});

test('YSI missing policy verdict and model errors never fall back to raw allowed',async({page})=>{
  const state=ysiCase();const f=await fixture(page,state);
  for(const change of [{effective_allowed:undefined},{score:null},{threshold:null},{judgement_schema:1},{policy:'jhj'}]){
    f.update({analysis_test:{...state.analysis_test,...change},analysis_measurements:{v3:{...state.analysis_measurements.v3,...change}}});
    await expect(page.getByTestId('scene-verdict')).toHaveText('판단불가');
    await expect(page.getByTestId('measurement-v3').locator('td').last()).toContainText('판단불가');
  }
  const invalid=ysiRow({score:null,effective_allowed:null,streak:0,condition_met:false,raw_verdict:'error',error:'invalid_model_output'});
  f.update({analysis_error:'invalid_model_output',analysis_judgement:ysiJudgement({...invalid,recent:[invalid],action_ready:false}),
    analysis_result:{...state.analysis_result,valid:false,allowed:null,error:'invalid_model_output',now:''},
    analysis_test:finished({...invalid,variant:'v3',status:'error'}),
    analysis_measurements:{v3:{...state.analysis_measurements.v3,...invalid,valid:false,allowed:null}}});
  await expect(page.getByTestId('scene-verdict')).toHaveText('응답형식오류');
  await expect(page.getByTestId('observed-action')).toHaveCount(0);
  await expect(page.getByTestId('ysi-photo-score')).toHaveText('점수 — · 기준 0.55');
  await expect(page.getByTestId('judgement-final')).toHaveText('말 걸기 불가');
  expect(f.commands).toEqual([]);
});

test('old schemas malformed score metadata and policy mode mismatch fail closed',async({page})=>{
  const state=ysiCase();const f=await fixture(page,state);const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.getByLabel('실제 행동',{exact:true}).selectOption('휴식');
  const start=page.getByRole('button',{name:'테스트 1회',exact:true});
  for(const change of [
    {analysis_schema:4},
    {analysis_judgement:{...state.analysis_judgement,schema:1}},
    {analysis_variant:'j'},
    {analysis_judgement:judgement()},
    {analysis_judgement:{...state.analysis_judgement,threshold:null}},
    {analysis_judgement:{...state.analysis_judgement,score:'0.55'}},
    {analysis_judgement:{...state.analysis_judgement,score:null}},
    {analysis_judgement:{...state.analysis_judgement,recent:[null]}},
  ]){
    f.update({analysis_schema:5,...state,...change});
    await expect(start).toBeDisabled();await expect(page.getByTestId('judgement-final')).toHaveCount(0);
    await expect(page.getByTestId('scene-verdict')).toHaveCount(0);
    await expect(page.getByLabel('판정 방식',{exact:true})).toBeDisabled();
  }
  f.update({analysis_schema:5,...state});await expect(start).toBeEnabled();
  expect(f.commands).toEqual([]);expect(errors).toEqual([]);
});

test('YSI policy and score display fit all widths and lock through cancellation drain',async({page})=>{
  const state=ysiCase({frequency:'occasional',score:.70});const f=await fixture(page,state);
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await expect(page.getByTestId('ysi-photo-score')).toHaveText('점수 0.7 · 기준 0.70');
    await page.getByRole('region',{name:'사진 분석'}).screenshot({path:`test-results/t102-ysi-${width}.png`});
  }
  for(const change of [
    {analysis_phase:'collecting',analysis_test:{...state.analysis_test,status:'collecting'}},
    {analysis_phase:'server',analysis_test:{...state.analysis_test,status:'running'},analyzing:true},
    {analysis_phase:'draining',analysis_test:{...state.analysis_test,status:'cancelled'},analyzing:false,analysis_draining:true},
  ]){
    f.update(change);await expect(page.getByLabel('판정 방식',{exact:true})).toBeDisabled();
    await expect(page.getByLabel('빈도',{exact:true})).toBeDisabled();
    await expect(page.getByTestId('judgement-final')).toHaveText('판정 중');
    await expect(page.getByTestId('scene-verdict')).toHaveText('판단불가');
  }
  f.disconnect();await expect(page.getByTestId('judgement-final')).toHaveCount(0);expect(f.commands).toEqual([]);
});

test('recent three completed analyses and current freshness stay distinct at all widths',async({page})=>{
  const recent=[1,2,3].map(number=>({run_id:'jhj-'+number,number,raw_verdict:'allowed',ended_at:'2026-11-29T01:02:03+00:00'}));
  const f=await fixture(page,{analysis_result:{...observation,allowed:true},analysis_test:finished(),
    analysis_judgement:judgement({frequency:'when_needed',required:3,streak:3,condition_met:true,recent})});
  await expect(page.getByTestId('scene-verdict')).toHaveText('가능');
  await expect(page.getByTestId('judgement-condition')).toHaveText('조건 충족 · 연속 3/3');
  await expect(page.getByTestId('judgement-current')).toHaveText('최신 관측 필요 · 자동 알림 꺼짐');
  await expect(page.getByRole('list',{name:'최근 3회 판정'}).getByRole('listitem')).toHaveCount(3);
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await page.getByRole('region',{name:'사진 분석'}).screenshot({path:`test-results/jhj-${width}.png`});
  }
  f.update({analysis_phase:'collecting',analysis_test:finished({status:'collecting'})});
  await expect(page.getByTestId('judgement-condition')).toHaveText('조건 충족 · 연속 3/3');
  await expect(page.getByLabel('빈도',{exact:true})).toBeDisabled();
  await page.reload();
  await expect(page.getByRole('list',{name:'최근 3회 판정'}).getByRole('listitem')).toHaveCount(3);
  expect(f.commands).toEqual([]);
});

test('raw errors do not become impossible and policy changes lock during drain or conversation',async({page})=>{
  const recent=['disallowed','unknown','error'].map((raw_verdict,i)=>({run_id:'r'+i,number:i+1,raw_verdict,ended_at:'2026-11-29T01:02:03+00:00'}));
  const f=await fixture(page,{analysis_judgement:judgement({frequency:'occasional',required:2,recent})});
  await expect(page.getByRole('list',{name:'최근 3회 판정'})).toContainText('1회차 · 불가');
  await expect(page.getByRole('list',{name:'최근 3회 판정'})).toContainText('2회차 · 판단불가');
  await expect(page.getByRole('list',{name:'최근 3회 판정'})).toContainText('3회차 · 오류');
  f.update({analysis_phase:'draining',analysis_draining:true});
  await expect(page.getByLabel('빈도',{exact:true})).toBeDisabled();
  await expect(page.getByLabel('판정 방식',{exact:true})).toBeDisabled();
  f.update({analysis_phase:'conversation',analysis_draining:false,active:true});
  await expect(page.getByLabel('판정 방식',{exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'상황 판단',exact:true})).toBeDisabled();
  f.update({active:false,analysis_phase:'paused'});
  await page.getByLabel('빈도',{exact:true}).selectOption('frequent');f.reject('선택 확인 필요');
  await expect(page.getByLabel('빈도',{exact:true})).toBeEnabled();
  await expect(page.getByLabel('빈도',{exact:true})).toHaveValue('occasional');
  expect(f.commands).toHaveLength(1);
});

test('server selection stays manual, waits for acknowledgment, and labels target-specific results',async({page})=>{
  const f=await fixture(page,{analysis_local_available:false,analysis_test:finished({server_target:'pc'}),analysis_result:observation,
    analysis_measurements:{j:{valid:true,allowed:false,total_s:42.4,roundtrip_s:32.2}}});
  const selector=page.getByLabel('요청 경로',{exact:true});
  await expect(selector).toHaveValue('pc');
  await expect(selector.locator('option[value="notebook"]')).toBeDisabled();
  await expect(page.getByText('직접 연결 설정 없음',{exact:true})).toBeVisible();
  f.update({analysis_local_available:true});
  await page.getByLabel('실제 행동',{exact:true}).selectOption('휴식');
  await selector.selectOption('notebook');
  expect(f.commands).toEqual([{type:'analysis_server_target',target:'notebook'}]);
  await expect(selector).toBeDisabled();
  await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeDisabled();
  f.update({analysis_server_target:'notebook',analysis_result:null,analysis_measurements:{}});
  await expect(selector).toBeEnabled();
  await expect(page.getByTestId('measurement-j')).toHaveText('J———');
  await expect(page.getByTestId('test-summary')).toContainText('PC 경유');
  await expect(page.locator('.benchmark-comparison caption')).toHaveText('모드별 최근 측정 · 노트북 직접(진단)');
  await page.clock.runFor(1500);expect(f.commands).toHaveLength(1);
  f.update({analysis_test:finished({run_id:'run-2',number:2,server_target:'notebook',total_s:16,roundtrip_s:5.8}),analysis_result:{...observation,generation_s:5},analysis_measurements:{j:{valid:true,allowed:false,total_s:16,roundtrip_s:5.8}}});
  await expect(page.getByTestId('test-summary')).toContainText('노트북 직접(진단)');
  await expect(page.getByTestId('measurement-j')).toHaveText('J16.0초5.8초불가');
  await selector.selectOption('pc');f.reject('전환 거부');await expect(selector).toBeEnabled();await expect(selector).toHaveValue('notebook');
});

test('server selector locks during collection, inference, drain and voice and hides outside diagnostic mode',async({page})=>{
  const f=await fixture(page);const selector=page.getByLabel('요청 경로',{exact:true});
  for(const changes of [
    {analysis_phase:'collecting',analysis_test:finished({status:'collecting'})},
    {analysis_phase:'server',analysis_test:finished({status:'running'}),analyzing:true},
    {analysis_phase:'draining',analysis_test:finished({status:'cancelled'}),analyzing:false,analysis_draining:true},
    {analysis_phase:'conversation',analysis_draining:false,active:true},
  ]){f.update(changes);await expect(selector).toBeDisabled();}
  f.update({analysis_phase:'paused',active:false});await expect(selector).toBeEnabled();
  f.update({diagnostic:false});await expect(selector).toHaveCount(0);expect(f.commands).toEqual([]);
});

test('execution location comes from response and relay timing stays separate from model and server',async({page})=>{
  const f=await fixture(page,{analysis_result:observation,analysis_test:finished({server_target:'pc'})});
  await expect(page.getByLabel('요청 경로',{exact:true})).toHaveValue('pc');
  await expect(page.getByTestId('execution-backend')).toHaveText('VLM 실행 위치 미확인');
  await expect(page.getByTestId('relay-time')).toHaveCount(0);
  f.update({analysis_server_target:'notebook'});
  await expect(page.getByTestId('execution-backend')).toHaveText('VLM 실행 위치 미확인');
  f.update({analysis_server_target:'pc',analysis_duration_s:4.2,analysis_result:{...observation,execution_backend:'notebook',relay_s:3.7,generation_s:2.7,server_s:2.9}});
  await expect(page.getByTestId('execution-backend')).toHaveText('VLM 실행 위치 · 노트북');
  for(const [id,value] of [['generation-time','2.7초'],['server-time','2.9초'],['relay-time','3.7초'],['analysis-duration','4.2초']])await expect(page.getByTestId(id)).toHaveText(value);
  await page.getByText('측정 상세',{exact:true}).click();
  await expect(page.getByRole('region',{name:'사진 분석'})).toContainText('서로 더하지 않음');
  f.update({analysis_result:{...observation,execution_backend:'pc'}});
  await expect(page.getByTestId('execution-backend')).toHaveText('VLM 실행 위치 미확인');
  await expect(page.getByTestId('relay-time')).toHaveCount(0);
  expect(f.commands).toEqual([]);
});

test('camera and PIR stay idle and selection never starts analysis',async({page})=>{
  const f=await fixture(page);
  await expect(page.getByTestId('analysis-status')).toHaveText('테스트 대기');
  await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeDisabled();
  await page.clock.runFor(1500);f.update({pir:true});
  await expect(page.getByTestId('photo-count')).toHaveText('0/3');expect(f.commands).toEqual([]);
  await page.getByRole('button',{name:'V1',exact:true}).click();
  expect(f.commands).toEqual([{type:'analysis_variant',variant:'v1'}]);
  f.update({analysis_variant:'v1',analysis_frame_count:1});
  await expect(page.getByTestId('photo-count')).toHaveText('0/1');
  await expect(page.getByTestId('variant-description')).toContainText('5회 누적 제외');
  await expect(page.getByRole('button',{name:/자동 분석/})).toHaveCount(0);
});
test('legacy V2 stays manual, uses three photos and distinct labels at all widths',async({page})=>{
  const f=await fixture(page);
  const modes=page.getByRole('group',{name:'측정 모드'});
  await expect(modes.getByRole('button')).toHaveCount(4);
  await modes.getByRole('button',{name:'V2 이전',exact:true}).click();
  expect(f.commands).toEqual([{type:'analysis_variant',variant:'v2_legacy'}]);
  f.update({analysis_variant:'v2_legacy',analysis_frame_count:3});
  await expect(page.getByTestId('variant-description')).toHaveText('영어 · 이전 휴식 판정');
  await expect(page.getByTestId('photo-count')).toHaveText('0/3');
  await expect(page.getByTestId('analysis-status')).toHaveText('테스트 대기');
  await expect(modes.getByRole('button',{name:'V2 이전',exact:true})).toHaveAttribute('aria-pressed','true');
  await page.getByLabel('실제 행동',{exact:true}).selectOption('휴식');
  await page.getByRole('button',{name:'테스트 1회',exact:true}).click();
  expect(f.commands.at(-1)).toEqual({type:'analyze',scenario:'휴식'});
  f.update({analysis_phase:'collecting',camera_can_analyze:false,analysis_test:finished({status:'collecting',variant:'v2_legacy',scenario:'휴식',total_s:null})});
  for(const label of ['V1','V2','J','V2 이전'])await expect(modes.getByRole('button',{name:label,exact:true})).toBeDisabled();
  for(const count of [1,2,3]){f.update({analysis_collection:collection(1,count)});await expect(page.getByTestId('photo-count')).toHaveText(count+'/3');}
  f.update({analysis_phase:'paused',camera_can_analyze:true,analysis_result:{...observation,variant:'v2_legacy',now:'The person is resting.',allowed:true,config:{prompt_id:'ysi-v2-legacy-rest',language:'en',max_pixels:262144,max_new_tokens:160,verdict_basis:'rest_only'}},
    analysis_test:finished({variant:'v2_legacy',scenario:'휴식'}),analysis_duration_s:32.2,analysis_recording:journal,
    analysis_measurements:{v2:{valid:true,allowed:false,total_s:41,roundtrip_s:30.8},v2_legacy:{valid:true,allowed:true,total_s:42.4,roundtrip_s:32.2}}});
  await expect(page.getByTestId('result-mode')).toHaveText('V2 이전 사진 분석 결과');
  await expect(page.getByTestId('test-summary')).toContainText('1회차 · V2 이전 · 휴식 · 완료');
  await expect(page.getByTestId('measurement-v2_legacy')).toHaveText('V2 이전42.4초32.2초가능');
  await expect(page.getByTestId('measurement-v2')).toHaveText('V241.0초30.8초불가');
  const panel=page.getByRole('region',{name:'사진 분석'});
  await expect(panel).not.toContainText('5.23');
  await expect(page.getByTestId('observed-action')).toHaveText('The person is resting.');
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await expect(modes.getByRole('button',{name:'V2 이전',exact:true})).toBeVisible();
    await panel.screenshot({path:`test-results/legacy-v2-panel-${width}.png`});
  }
  await page.getByText('측정 상세',{exact:true}).click();
  await expect(panel.getByText('262144 / 160',{exact:true})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  expect(f.commands).toHaveLength(2);
});
test('explicit start contains scenario and blocks duplicates until backend acknowledgment',async({page})=>{
  const f=await fixture(page);const start=page.getByRole('button',{name:'테스트 1회',exact:true});
  await page.getByLabel('실제 행동',{exact:true}).selectOption('휴대폰 보기');await start.click();
  await expect(start).toBeDisabled();await expect(page.getByRole('button',{name:'V2',exact:true})).toBeDisabled();
  expect(f.commands).toEqual([{type:'analyze',scenario:'휴대폰 보기'}]);
  f.update({analysis_phase:'collecting',camera_can_analyze:false,analysis_test:finished({status:'collecting',scenario:'휴대폰 보기',total_s:null,saved:false})});
  await expect(start).toBeDisabled();await expect(page.getByLabel('실제 행동',{exact:true})).toBeDisabled();
  for(const count of [1,2,3]){f.update({analysis_collection:collection(1,count)});await expect(page.getByTestId('photo-count')).toHaveText(count+'/3');await expect(page.locator('.photo-slots .captured')).toHaveCount(count);}
  f.update({analysis_phase:'paused',camera_can_analyze:true,analysis_test:finished({scenario:'휴대폰 보기'}),analysis_result:observation,analysis_recording:journal});
  await expect(start).toBeEnabled();await expect(page.getByTestId('recording-status')).toHaveText('JSONL · 1회차 기록');expect(f.commands).toHaveLength(1);
});
test('custom action needs text and rejected start can be retried',async({page})=>{
  const f=await fixture(page);await page.getByLabel('실제 행동',{exact:true}).selectOption('직접 입력');
  const start=page.getByRole('button',{name:'테스트 1회',exact:true});
  await page.getByLabel('행동 직접 입력').fill('   ');await expect(start).toBeDisabled();
  await page.getByLabel('행동 직접 입력').fill('  창밖 보기  ');await start.click();
  expect(f.commands.at(-1)).toEqual({type:'analyze',scenario:'창밖 보기'});
  f.reject('카메라를 확인해 주세요.');await expect(start).toBeEnabled();await start.click();
  expect(f.commands.filter(c=>c.type==='analyze')).toHaveLength(2);
});
test('backend times include collection and completion returns to idle',async({page})=>{
  const f=await fixture(page,{analysis_phase:'collecting',analysis_test:finished({status:'collecting',collection_s:null,total_s:null}),analysis_total_elapsed_s:5.2});
  await expect(page.getByTestId('test-total')).toHaveText('5.2초');await page.clock.runFor(1000);await expect(page.getByTestId('test-total')).toHaveText('5.2초');
  f.update({analysis_phase:'server',analyzing:true,analysis_collection:collection(1,3),analysis_elapsed_s:12.34,analysis_test:finished({status:'running',roundtrip_s:null,total_s:null}),analysis_total_elapsed_s:22.54});
  await expect(page.getByTestId('analysis-status')).toHaveText('전체 왕복 진행 · 12.3초');await expect(page.getByTestId('test-total')).toHaveText('22.5초');
  await page.reload();await expect(page.getByTestId('test-total')).toHaveText('22.5초');
  f.update({analysis_phase:'paused',analyzing:false,analysis_test:finished(),analysis_result:observation,analysis_duration_s:32.2});
  for(const [id,value] of [['test-total','42.4초'],['collection-time','10.2초'],['test-roundtrip','32.2초'],['generation-time','12.2초'],['server-time','31.0초']])await expect(page.getByTestId(id)).toHaveText(value);
  await expect(page.getByTestId('analysis-status')).toHaveText('테스트 대기');expect(f.commands).toEqual([]);
});
test('missing and disconnected timings never invent zero or NaN',async({page})=>{
  const f=await fixture(page,{analysis_phase:'server',analysis_result:observation,analysis_test:finished({status:'running'})});
  for(const value of [undefined,null,'UNKNOWN','12',-1]){f.update({analysis_elapsed_s:value,analysis_duration_s:value,analysis_total_elapsed_s:value});await expect(page.getByTestId('analysis-status')).toHaveText('분석 중');await expect(page.getByTestId('analysis-duration')).toHaveText('—');await expect(page.getByTestId('test-total')).toHaveText('—');}
  f.update({analysis_elapsed_s:0,analysis_duration_s:0,analysis_total_elapsed_s:0});await expect(page.getByTestId('test-total')).toHaveText('0.0초');
  f.disconnect();await expect(page.getByTestId('analysis-status')).toHaveText('연결 끊김');await expect(page.getByTestId('test-total')).toHaveCount(0);await expect(page.getByTestId('analysis-duration')).toHaveCount(0);
});
test('cancel keeps identity and blocks new work until outstanding request drains',async({page})=>{
  const f=await fixture(page,{analysis_phase:'server',analyzing:true,camera_can_analyze:false,analysis_test:finished({status:'running'})});
  await page.getByRole('button',{name:'테스트 취소',exact:true}).click();expect(f.commands).toEqual([{type:'cancel_analysis'}]);
  f.update({analysis_phase:'draining',analyzing:false,analysis_draining:true,analysis_test:finished({status:'cancelled',total_s:null,roundtrip_s:null})});
  await expect(page.getByTestId('analysis-status')).toHaveText('이전 요청 종료 대기');await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeDisabled();await expect(page.getByRole('button',{name:'V1',exact:true})).toBeDisabled();await expect(page.getByTestId('test-summary')).toContainText('1회차 · J · 독서 · 취소');
  f.update({analysis_phase:'paused',analysis_draining:false,camera_can_analyze:true});await expect(page.getByRole('button',{name:'V1',exact:true})).toBeEnabled();
});
test('review uses exact run id and notes, waits for acknowledgment and resets on new run',async({page})=>{
  const f=await fixture(page,{analysis_test:finished(),analysis_recording:journal,analysis_result:observation});const save=page.getByRole('button',{name:'평가 저장',exact:true});
  await expect(save).toBeDisabled();await page.getByLabel('행동 설명 정확도',{exact:true}).selectOption('correct');await page.getByLabel('가능·불가 판정 정확도',{exact:true}).selectOption('incorrect');
  const notes='책을 읽음\n판정 확인 필요';await page.getByLabel('특이사항',{exact:true}).fill(notes);await save.click();
  expect(f.commands.at(-1)).toEqual({type:'analysis_review',run_id:'run-1',accuracy:'correct',verdict_accuracy:'incorrect',notes});
  await expect(save).toBeDisabled();await expect(page.getByText('평가 저장 중',{exact:true})).toBeVisible();
  f.update({analysis_test:finished({accuracy:'correct',verdict_accuracy:'incorrect',notes})});await expect(page.getByText('파일에 저장됨',{exact:true})).toBeVisible();
  f.update({analysis_test:finished({run_id:'run-2',number:2,scenario:'휴식'})});await expect(page.getByLabel('행동 설명 정확도',{exact:true})).toHaveValue('unrated');await expect(page.getByLabel('특이사항',{exact:true})).toHaveValue('');await expect(page.getByText('2회차 평가',{exact:true})).toBeVisible();
  await page.reload();await expect(page.getByText('2회차 평가',{exact:true})).toBeVisible();
});
test('failed saving stays visible and retry does not start inference',async({page})=>{
  const f=await fixture(page,{analysis_test:finished({saved:false}),analysis_recording:{...journal,error:'저장할 수 없습니다.',pending_count:1}});
  await expect(page.getByTestId('recording-status')).toHaveText('파일 저장 실패');await expect(page.getByTestId('recording-path')).toHaveText(journal.path);
  await page.getByLabel('실제 행동',{exact:true}).selectOption('독서');await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'기록 저장 재시도',exact:true}).click();expect(f.commands).toEqual([{type:'retry_recording'}]);
  f.update({analysis_test:finished(),analysis_recording:journal});await expect(page.getByTestId('recording-status')).toHaveText('JSONL · 1회차 기록');await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeEnabled();
});
test('observations and conversation text stay verbatim',async({page})=>{
  const text='reading an open book\n손을 움직이고 있어요.';
  await fixture(page,{analysis_result:{...observation,now:text},analysis_test:finished(),transcripts:[{id:'u',role:'user',text:'편하게 이야기하고 싶어요.'},{id:'a',role:'assistant',text:'편하게 말씀해 주세요.'}]});
  await expect(page.getByTestId('observed-action')).toHaveText(text);await expect(page.locator('.turn.user p')).toHaveText('편하게 이야기하고 싶어요.');await expect(page.locator('.turn.assistant p')).toHaveText('편하게 말씀해 주세요.');await expect(page.getByRole('heading',{level:1})).toHaveText('MindMate 테스트');await expect(page.locator('.hero p,footer')).toHaveCount(0);
  const panel=page.getByRole('region',{name:'사진 분석'});await expect(panel).not.toContainText(observation.past);await expect(panel).toContainText('사진에 대한 판단 · 자동 알림 꺼짐');
});
test('invalid output remains an error with known times and no automatic retry',async({page})=>{
  const f=await fixture(page);
  for(const [error,label] of [['invalid_model_output','응답형식오류'],['output_limit','출력한도'],['inference_error','추론오류']]){
    f.update({analysis_phase:'paused',analysis_error:error,analysis_duration_s:4.6,analysis_test:finished({status:'error',error,total_s:14.8,roundtrip_s:4.6}),analysis_result:{...observation,valid:false,allowed:null,error,now:'',generation_s:null,server_s:4.1},analysis_measurements:{v1:{valid:true,allowed:false,total_s:2.2,roundtrip_s:2.1},j:{valid:false,allowed:null,error,total_s:14.8,roundtrip_s:4.6}}});
    await expect(page.getByTestId('scene-verdict')).toHaveText(label);await expect(page.getByTestId('observed-action')).toHaveCount(0);await expect(page.getByTestId('generation-time')).toHaveText('—');await expect(page.getByTestId('server-time')).toHaveText('4.1초');await expect(page.getByTestId('analysis-duration')).toHaveText('4.6초');await expect(page.getByTestId('measurement-j')).toHaveText('J14.8초4.6초'+label);await expect(page.getByTestId('measurement-v1')).toHaveText('V12.2초2.1초불가');await expect(page.getByTestId('measurement-v2')).toHaveText('V2———');
  }
  await expect(page.getByRole('alert')).not.toContainText('자동 재시도');expect(f.commands).toEqual([]);f.update({analysis_error:'transport_error',analysis_result:null});await expect(page.getByTestId('scene-verdict')).toHaveCount(0);
});
test('off conversation missing data and disconnect disable tests',async({page})=>{
  const f=await fixture(page);await page.getByLabel('실제 행동',{exact:true}).selectOption('독서');
  for(const changes of [{analysis_schema:3},{analysis_schema:5,analysis_collection:null},{analysis_collection:{count:4}},{analysis_collection:collection(null,0),active:true,analysis_phase:'conversation'},{active:false,analysis_phase:'off',camera_can_analyze:false}]){f.update(changes);await expect(page.getByRole('button',{name:'테스트 1회',exact:true})).toBeDisabled();}
  f.update({analysis_schema:5,analysis_collection:collection(9,2),analysis_phase:'collecting'});await page.reload();await expect(page.getByTestId('photo-count')).toHaveText('2/3');f.disconnect();await expect(page.getByTestId('photo-count')).toHaveText('확인 중');await expect(page.getByTestId('analysis-status')).toHaveText('연결 끊김');
});
test('hand readiness remains limited to hand mode and STOP stays immediate',async({page})=>{
  const f=await fixture(page);
  for(const status of ['ready','hand','open','stop']){f.update({camera_status:status,camera_hand_ack:true,camera_hand_enabled:true});await expect(page.locator('.camera-state')).toHaveText('영상 수신 중');await expect(page.locator('.hand-status')).toHaveCount(0);await expect(page.getByTestId('hand-hold-policy')).toHaveCount(0);}
  f.update({active:true,camera_mode:'hand',mode:'listening',analysis_phase:'conversation',camera_status:'ready',camera_hand_ack:false});await expect(page.locator('.hand-status')).toHaveText('손바닥 감지 준비 중');f.update({camera_hand_ack:true});await expect(page.locator('.hand-status')).toHaveText('감지 준비됨');await expect(page.getByTestId('hand-hold-policy')).toHaveText('손바닥 1초 유지 · 엄지 제외');
  await page.getByRole('button',{name:/손바닥 STOP/}).click();expect(f.commands).toEqual([{type:'stop'}]);f.update({camera_status:'stale'});await expect(page.locator('.hand-status')).toContainText('손 감지 신호 지연');f.update({camera_status:'error'});await expect(page.locator('.hand-status')).toContainText('손 감지 연결 실패');f.update({active:false,camera_mode:'scene'});await expect(page.locator('.hand-status')).toHaveCount(0);
});
for(const width of [1280,390,320])test('manual test and review fit '+width+'px',async({page})=>{
  await page.setViewportSize({width,height:1000});const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await fixture(page,{analysis_result:{...observation,execution_backend:'notebook',relay_s:31.5,run_index:1,config:{prompt_id:'mock-prompt',language:'ko',max_pixels:250000,max_new_tokens:512,verdict_basis:'mock-focus'}},analysis_test:finished({server_target:'pc'}),analysis_recording:journal,analysis_collection:collection(1,3),analysis_duration_s:32.2,analysis_measurements:{v1:{valid:false,error:'invalid_model_output',total_s:4.8,roundtrip_s:4.6},j:{valid:true,allowed:false,total_s:42.4,roundtrip_s:32.2}}});
  await expect(page.getByTestId('scene-verdict')).toHaveText('불가');expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();await expect(page.getByRole('checkbox',{name:/대화 저장/})).not.toBeChecked();await expect(page.getByRole('heading',{name:'Task 알림 시험'})).toHaveCount(0);
  await page.screenshot({path:'test-results/manual-'+width+'.png',fullPage:true});await page.getByRole('region',{name:'사진 분석'}).screenshot({path:'test-results/manual-panel-'+width+'.png'});await page.getByText('측정 상세',{exact:true}).click();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();expect(errors).toEqual([]);
});
