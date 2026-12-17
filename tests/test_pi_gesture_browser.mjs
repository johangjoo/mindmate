// In-process synthetic WebSocket and local assets only; no device or API access.
import {chromium} from '../pc_test_app/node_modules/playwright/index.mjs';
import http from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=path.resolve('raspberry_pi/kiosk/display');
const out=path.resolve('outputs/t214/ui');
await fs.mkdir(out,{recursive:true});
const server=http.createServer(async(req,res)=>{
  const name=new URL(req.url,'http://localhost').pathname.slice(1)||'index.html';
  if(!['index.html','app.js','characters.js','style.css'].includes(name)&&!/^assets\/characters\/(study|cooking)\/\w+\.svg$/.test(name)){res.writeHead(404).end();return;}
  try{res.writeHead(200,{'Content-Type':{'.html':'text/html; charset=utf-8','.css':'text/css','.js':'application/javascript','.svg':'image/svg+xml'}[path.extname(name)]}).end(await fs.readFile(path.join(root,name)));}
  catch{res.writeHead(404).end();}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const origin=`http://127.0.0.1:${server.address().port}`;
const browser=await chromium.launch({channel:'msedge',headless:true});
const checks=[],layouts=[];
try{
  const page=await browser.newPage({viewport:{width:720,height:1280},reducedMotion:'reduce'});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
    window.commands=[];window.autoConnect=true;
    window.state={type:'state',mode:'idle',wake_seq:0,gesture:'ready',pir:'clear',tts_model:'qwen-1.7b',tts_status:'ready',memory_enabled:true,scene_auto:true};
    window.WebSocket=class{
      static OPEN=1;readyState=1;
      constructor(){window.fakeSocket=this;setTimeout(()=>{if(window.autoConnect)this.publish();},10);}
      publish(){this.onmessage?.({data:JSON.stringify(window.state)});}
      send(raw){window.commands.push(JSON.parse(raw));}
      close(){}
    };
  });
  await page.goto(origin);
  await page.waitForFunction(()=>window.MindmateUI.getState().connected&&document.querySelector('#sprite').naturalWidth>0);
  const gesture=page.locator('#robotGesture');
  const intervention=page.locator('#robotIntervention');
  const publish=changes=>page.evaluate(data=>{Object.assign(window.state,data);window.fakeSocket.publish();},changes);
  assert.equal(await gesture.isVisible(),true);
  assert.equal(await gesture.innerText(),'손 감지 꺼짐');
  assert.equal(await intervention.isVisible(),true);
  assert.equal(await intervention.innerText(),'선제개입 대기');
  assert.equal(await page.locator('button:visible').count(),1);
  await page.screenshot({path:path.join(out,'gesture-idle-720x1280.png')});
  const labels={off:'손 감지 꺼짐',starting:'손 감지 준비 중',ready:'손 감지 준비',hand:'손 감지',open:'손바닥 · 0.6초 유지',stop:'손바닥 인식',clipped:'손끝 잘림 · 손을 뒤로',stale:'손 감지 지연',error:'손 감지 연결 확인'};
  for(const mode of ['connecting','speaking','listening']){
    for(const [state,label] of Object.entries(labels)){
      await publish({mode,gesture:state});
      assert.equal(await gesture.innerText(),label,`${mode}/${state}`);
      assert.equal(await gesture.getAttribute('data-state'),state);
    }
  }
  await publish({mode:'listening',gesture:'stop'});
  assert(!/중단|종료/.test(await gesture.innerText()),'Recognition does not claim playback stopped');
  await publish({mode:'idle',gesture:'stop'});
  assert.equal(await gesture.innerText(),'손 감지 꺼짐');
  await publish({gesture_test:true,gesture:'open'});
  assert.equal(await gesture.innerText(),labels.open);
  await publish({gesture_test:false,gesture:'error'});
  assert.equal(await gesture.innerText(),labels.error);
  await publish({gesture:'unrecognized-state',mode:'listening'});
  assert.equal(await gesture.innerText(),labels.off);
  checks.push('All 9 gesture states including clipped fingertips, paused standby, live preview, errors and listening recognition');
  await page.setViewportSize({width:1280,height:720});
  const interventionLabels={idle:'선제개입 대기',collecting:'수집 중 1/3',judging:'판단 중',preparing:'개입 준비 중',playing:'선제개입',skipped:'개입 안 함',error:'판단 오류',disconnected:'선제개입 연결 대기'};
  for(const [state,label] of Object.entries(interventionLabels)){
    await publish({mode:state==='playing'?'speaking':'idle',gesture:'ready',intervention_state:state,scene_progress:{count:1}});
    assert.equal(await intervention.innerText(),label);
    assert.equal(await intervention.getAttribute('data-state'),state);
    await page.screenshot({path:path.join(out,`intervention-${state}-1280x720.png`)});
  }
  for(const [count,expected] of [[0,0],[1,1],[2,2],[3,3],[-1,0],[4,3],[null,0],['2',0],[1.5,0]]){
    await publish({intervention_state:'collecting',scene_progress:{count}});
    assert.equal(await intervention.innerText(),`수집 중 ${expected}/3`);
  }
  await publish({scene_progress:null});
  assert.equal(await intervention.innerText(),'수집 중 0/3');
  for(const state of [null,'unknown','__proto__']){
    await publish({mode:'speaking',intervention_state:state,scene_status:'analyzing',scene_judgement:{condition_met:true},proactive:'발화 중'});
    assert.equal(await intervention.innerText(),'선제개입 대기','Other fields cannot imply actual intervention');
  }
  for(const reason of ['허용시간 밖','알릴 일정 없음']){
    await publish({mode:'idle',intervention_state:'idle',proactive:reason});
    assert.equal(await intervention.innerText(),'선제개입 대기');
  }
  checks.push('All 8 intervention states and 0..3 collection counts; only intervention_state drives the indicator');
  await publish({intervention_state:'playing'});
  await publish({gesture:'stop'});
  await page.evaluate(()=>{window.autoConnect=false;window.fakeSocket.onclose();});
  assert.equal(await gesture.innerText(),'손 감지 연결 대기');
  assert.equal(await gesture.getAttribute('data-state'),'off');
  assert.equal(await intervention.innerText(),'선제개입 연결 대기');
  assert.equal(await intervention.getAttribute('data-state'),'disconnected');
  await page.waitForTimeout(600);
  await page.evaluate(()=>{window.autoConnect=true;Object.assign(window.state,{mode:'idle',gesture:'ready',intervention_state:'idle'});window.fakeSocket.publish();});
  assert.equal(await gesture.innerText(),labels.off);
  checks.push('Disconnect removes stale recognition; reconnect returns to standby');
  const separate=(a,b)=>a.x+a.width<=b.x||b.x+b.width<=a.x||a.y+a.height<=b.y||b.y+b.height<=a.y;
  for(const [width,height] of [[720,1280],[1280,720],[390,844],[320,568],[844,390],[800,480]]){
    await page.setViewportSize({width,height});
    await publish({mode:'speaking',gesture:'clipped',pir:'motion',intervention_state:'disconnected'});
    const sprite=await page.locator('#sprite').boundingBox(),power=await page.locator('#powerButton').boundingBox();
    assert.deepEqual([power.width,power.height],[104,104]);
    const boxes=[];
    for(const id of ['robotWake','robotPir','robotGesture','robotIntervention']){
      const box=await page.locator('#'+id).boundingBox();
      assert(box&&box.x>=0&&box.y>=0&&box.x+box.width<=width&&box.y+box.height<=height,`${id} fits ${width}x${height}`);
      assert(separate(box,sprite),`${id} avoids character at ${width}x${height}`);
      assert(separate(box,power),`${id} avoids power at ${width}x${height}`);
      for(const previous of boxes)assert(separate(box,previous),`Status lines do not overlap`);
      boxes.push(box);
    }
    assert(separate(sprite,power),`Character avoids power at ${width}x${height}`);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&document.documentElement.scrollHeight<=innerHeight),true);
    await page.screenshot({path:path.join(out,`gesture-clipped-${width}x${height}.png`)});
    layouts.push({width,height,sprite,power,indicators:boxes});
  }
  checks.push('Six portrait, landscape and small layouts: 4 indicators, avatar and 104px power do not overlap');
  await page.setViewportSize({width:720,height:1280});
  await publish({mode:'listening',gesture:'stop',pir:'clear'});
  await page.screenshot({path:path.join(out,'gesture-recognized-720x1280.png')});
  await page.locator('#powerButton').click();
  assert.equal(await page.locator('#powerDialog').isVisible(),true);
  await page.locator('#powerCancel').click();
  assert.equal(await page.locator('#powerDialog').isVisible(),false);
  assert.deepEqual(await page.evaluate(()=>window.commands),[]);
  await page.goto(origin+'/?diagnostics=1');
  await page.waitForFunction(()=>window.MindmateUI.getState().connected);
  assert.equal(await gesture.isVisible(),false);
  assert.equal(await intervention.isVisible(),false);
  assert.equal(await page.locator('.controls').isVisible(),true);
  await publish({mode:'listening',gesture:'stop'});
  assert.equal(await page.locator('#gestureLabel').innerText(),'손바닥 인식');
  await publish({gesture:'clipped'});
  assert.equal(await page.locator('#gestureLabel').innerText(),'손끝 잘림 · 손을 뒤로');
  checks.push('Power cancellation sends no command; diagnostics keeps its controls and neutral recognition label');
  assert.deepEqual(errors,[]);
  await fs.writeFile(path.join(out,'result.json'),JSON.stringify({ok:true,checks,layouts,errors,devicesOpened:false},null,2));
  console.log(JSON.stringify({ok:true,checks}));
}finally{await browser.close();await new Promise(resolve=>server.close(resolve));}
