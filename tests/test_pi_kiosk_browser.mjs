// Synthetic kiosk snapshots only. No device, server API, model or account access.
import {chromium} from '../pc_test_app/node_modules/playwright/index.mjs';
import http from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';

const root = path.resolve('raspberry_pi/kiosk/display');
const out = path.resolve('outputs/t210/ui/kiosk-regression');
await fs.mkdir(out, {recursive:true});
const server = http.createServer(async (req, res) => {
  const name = new URL(req.url, 'http://localhost').pathname.replace(/^\//, '') || 'index.html';
  if (!['index.html','app.js','style.css','characters.js'].includes(name) && !/^assets\/characters\/(study|cooking)\/(idle|blink|talk1|talk2)\.svg$/.test(name)) {
    res.writeHead(404); res.end(); return;
  }
  const types = {'.html':'text/html; charset=utf-8','.js':'application/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.svg':'image/svg+xml'};
  res.writeHead(200, {'Content-Type':types[path.extname(name)]});
  res.end(await fs.readFile(path.join(root,name)));
});
await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
const browser = await chromium.launch({channel:'msedge',headless:true});
try {
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => {
    window.commands = [];
    window.state = {type:'state',language_ready:true,response_language:'ko',language_version:0,mode:'idle',tts_model:'qwen-1.7b',tts_status:'서버 연결됨',memory_enabled:true,memory_status:'waiting',memory_pending_count:2,proactive_method:'jhj',proactive_frequency:'high',gesture:'open',pir:'clear',scene_status:'idle',scene_auto:true,proactive:'움직임 대기'};
    window.WebSocket = class {
      static OPEN = 1;
      readyState = 1;
      constructor() { window.fakeSocket = this; setTimeout(() => this.publish(),10); }
      publish() { this.onmessage?.({data:JSON.stringify(window.state)}); }
      send(raw) {
        const cmd = JSON.parse(raw); window.commands.push(cmd);
        if (cmd.type === 'set_response_language') {
          window.state.response_language = cmd.language;
          window.state.language_version++;
        }
        if (cmd.type === 'set_memory_enabled') window.state.memory_enabled=cmd.enabled;
        if (cmd.type === 'set_proactive_frequency') window.state.proactive_frequency=cmd.frequency;
        if (cmd.type === 'set_gesture_test') window.state.gesture_test=cmd.enabled;
        if (cmd.type === 'request_scene_analysis') window.state.scene_status='collecting';
        this.publish();
      }
      close() {}
    };
  });
  const home = `http://127.0.0.1:${server.address().port}/`;
  await page.goto(home);
  const wake = page.locator('#robotWake');
  const pir = page.locator('#robotPir');
  const publish = changes => page.evaluate(data => {
    Object.assign(window.state, data);
    window.fakeSocket.publish();
  }, changes);
  await page.waitForFunction(() => window.MindmateUI.getState().connected);
  // The first counter value may reflect an earlier call, including after a reload.
  await publish({wake_seq:5});
  assert.equal(await wake.innerText(), '호출어 대기');
  assert.equal(await pir.innerText(), '움직임 없음');
  await publish({mode:'speaking', pir:'motion'});
  assert.equal(await wake.innerText(), '말하는 중');
  assert.equal(await pir.innerText(), '움직임 감지');
  await publish({wake_seq:6, mode:'listening'});
  assert.equal(await wake.innerText(), '호출어 감지');
  await publish({pir:'clear'});
  assert.equal(await wake.innerText(), '호출어 감지');
  await wake.getByText('듣는 중', {exact:true}).waitFor({timeout:5000});
  await publish({wake_seq:7, pir:'motion'});
  await page.evaluate(() => window.fakeSocket.onclose());
  assert.equal(await wake.innerText(), '음성 연결 대기');
  assert.equal(await pir.innerText(), '인체감지 연결 대기');
  await page.goto(home + '?diagnostics=1');
  assert.equal(await wake.isVisible(), false);
  assert.equal(await pir.isVisible(), false);
  await page.getByText('서버 연결됨',{exact:true}).waitFor();
  assert.equal(await page.getByText('Qwen 1.7B',{exact:true}).count(),1);
  await page.evaluate(() => {window.state.tts_model='Realtime · cedar';window.fakeSocket.publish();});
  await page.getByText('Realtime · cedar',{exact:true}).waitFor();
  assert.equal(await page.getByText('공부 모드',{exact:true}).count(),0);
  assert.equal(await page.locator('#automaticStatus').innerText(),'자동 발화 켜짐');
  assert.equal(await page.locator('#proactiveStatus').innerText(),'움직임 대기');
  assert.equal(await page.locator('#gestureLabel').innerText(),'손바닥 · 0.6초 유지');
  assert.match(await page.locator('#frameTransferHint').innerText(),/사진 3장 자동 전송/);
  assert.equal(await page.locator('#gestureTest').innerText(),'미리보기 켜기');
  await page.evaluate(() => {window.state.pir='error';window.state.pir_notice='PIR 입력 설정 실패 · 배선과 GPIO 사용 상태 확인';window.fakeSocket.publish();});
  assert.equal(await page.locator('#pirNotice').innerText(),'PIR 입력 설정 실패 · 배선과 GPIO 사용 상태 확인');
  assert.equal(await page.locator('#pirNotice').isVisible(),true);
  await page.evaluate(() => {window.state.pir='clear';window.fakeSocket.publish();});
  assert.equal(await page.locator('#pirNotice').isVisible(),false);
  assert.match(await page.locator('#memoryStatus').innerText(),/2\/5회/);
  await page.getByRole('button',{name:'필요할 때만',exact:true}).click();
  assert.equal(await page.getByRole('button',{name:'필요할 때만',exact:true}).getAttribute('aria-pressed'),'true');
  assert.equal(await page.locator('#frequencyRule').innerText(),'연속 3회 허용 시 통과');
  await page.locator('#memoryToggle').click();
  assert.equal(await page.locator('#memoryToggle').innerText(),'꺼짐');
  await page.getByRole('button',{name:'장면 분석',exact:true}).click();
  assert.equal(await page.locator('#sceneTest').isDisabled(),true);
  await page.evaluate(() => {window.state.mode='listening';window.fakeSocket.publish();});
  assert.equal(await page.locator('#memoryToggle').isDisabled(),true);
  const selector = page.getByLabel('답변 언어');
  await selector.selectOption('ja');
  assert.deepEqual(await page.evaluate(()=>window.commands.at(-1)),{type:'set_response_language',language:'ja',version:0});
  assert.equal(await selector.inputValue(),'ja');
  await page.evaluate(() => {window.state.response_language='zh';window.state.language_version=2;window.fakeSocket.publish();});
  assert.equal(await selector.inputValue(),'zh');
  assert.equal(await page.getByRole('button',{name:'가끔',exact:true}).isDisabled(),true);
  await page.evaluate(() => {window.state.mode='idle';window.state.scene_status='complete';window.state.scene_judgement={streak:3,required:3,condition_met:true,action_ready:false,reason:'판단 유효시간 지남'};window.state.scene_observation='사람이 책상 앞에서 쉬고 있다.\n<관찰 원문>';window.fakeSocket.publish();});
  assert.equal(await page.locator('#sceneReason').innerText(),'판단 유효시간 지남');
  assert.equal(await page.locator('#sceneObservation').isVisible(),false);
  await page.getByText('관찰 결과',{exact:true}).click();
  assert.equal(await page.locator('#sceneObservation').innerText(),'사람이 책상 앞에서 쉬고 있다.\n<관찰 원문>');
  assert.equal(await page.locator('#sceneObservation').locator('*').count(),0);
  await page.evaluate(() => {
    window.state.proactive_method='v3_5';
    window.state.scene_judgement={frequency:'low',threshold:.85,score:.8,attention:'CASUAL',condition_met:false,action_ready:false,reason:'점수 미달'};
    window.fakeSocket.publish();
  });
  assert.equal(await page.locator('#sceneMethod').innerText(),'YSI V3.5');
  assert.equal(await page.locator('#frequencyRule').innerText(),'여가·휴식 중 0.85점 이상');
  assert.equal(await page.locator('#sceneResult').innerText(),'여가·휴식 · 0.8점');
  assert.equal(await page.locator('#sceneReason').innerText(),'점수 미달');
  for (const [width,height] of [[1280,720],[720,1280],[390,844]]) {
    await page.setViewportSize({width,height});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
    assert.equal(await page.locator('#sprite').evaluate(image => image.complete && image.naturalWidth>0),true);
    await page.screenshot({path:path.join(out,`kiosk-${width}x${height}.png`),fullPage:true});
  }
  await page.evaluate(() => {window.state.scene_observation='';window.state.scene_judgement=null;window.fakeSocket.publish();});
  assert.equal(await page.locator('#sceneDetails').isVisible(),false);
  assert.equal(await page.locator('#sceneReason').isVisible(),false);
  await page.evaluate(() => {window.state.scene_auto=false;window.fakeSocket.publish();});
  assert.equal(await page.locator('#automaticStatus').innerText(),'자동 발화 꺼짐');
  assert.equal(await page.locator('#proactiveStatus').isVisible(),false);
  assert.equal(await page.locator('#frameTransferHint').innerText(),'장면 분석 시 사진 3장을 서버로 전송');
  assert.deepEqual(errors,[]);
  await fs.writeFile(path.join(out,'result.json'),JSON.stringify({widths:[1280,720,390],errors,commands:await page.evaluate(()=>window.commands),devicesOpened:false},null,2));
  console.log('Pi kiosk UI: 3 viewport sizes, persisted-state commands, disabled-in-conversation controls, no page errors.');
} finally {
  await browser.close();
  await new Promise(resolve=>server.close(resolve));
}
