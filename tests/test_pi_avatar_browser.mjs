// Local image fixtures + fake WebSocket. No Pi, API, microphone or generation calls.
import {chromium} from '../pc_test_app/node_modules/playwright/index.mjs';
import http from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import zlib from 'node:zlib';

const root = path.resolve('raspberry_pi/kiosk/display');
const out = path.resolve('outputs/t210/ui/avatar-regression');
await fs.mkdir(out, {recursive:true});
function syntheticPng() {
  function chunk(type, data) {
    const body = Buffer.concat([Buffer.from(type), data]);
    let crc = 0xffffffff;
    for (const byte of body) {
      crc ^= byte;
      for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
    }
    const prefix = Buffer.alloc(4), suffix = Buffer.alloc(4);
    prefix.writeUInt32BE(data.length); suffix.writeUInt32BE((crc ^ 0xffffffff) >>> 0);
    return Buffer.concat([prefix, body, suffix]);
  }
  const header = Buffer.alloc(13); header.writeUInt32BE(768); header.writeUInt32BE(768,4); header[8]=8;header[9]=6;
  const raw = Buffer.alloc(768 * (1 + 768*4));
  for (let y=0;y<768;y++) for(let x=0;x<768;x++) {
    const i=y*(1+768*4)+1+x*4;
    if ((x-384)**2+(y-384)**2 < 270**2) {raw[i]=60;raw[i+1]=190;raw[i+2]=170;raw[i+3]=255;}
  }
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',header),chunk('IDAT',zlib.deflateSync(raw)),chunk('IEND',Buffer.alloc(0))]);
}
const fixtures = {};
const liveFixtures = false;
for (const frame of ['idle','talk_1','talk_2']) {
  fixtures[frame] = syntheticPng();
}
const requests = [], held = new Map();
const holdIds = new Set();
const badId = 'c'.repeat(32);
let recoverBadImage = false;
const server = http.createServer(async (req, res) => {
  const name = new URL(req.url, 'http://localhost').pathname.replace(/^\//, '') || 'index.html';
  const avatar = /^avatar\/([0-9a-f]{64})\/([0-9a-f]{32})\/(idle|talk_1|talk_2)\.png$/.exec(name);
  if (avatar) {
    requests.push({id:avatar[2], frame:avatar[3], scope:avatar[1]});
    if (holdIds.has(avatar[2]) && avatar[3] === 'talk_2') await new Promise(resolve => held.set(avatar[2],resolve));
    res.writeHead(200, {'Content-Type':'image/png','Cache-Control':'no-store'});
    res.end(avatar[2] === badId && avatar[3] === 'talk_2' && !recoverBadImage ? Buffer.from('invalid PNG') : fixtures[avatar[3]]);
    return;
  }
  if (!['index.html','app.js','style.css','characters.js'].includes(name) && !/^assets\/characters\/(study|cooking)\/(idle|blink|talk1|talk2)\.svg$/.test(name)) {
    res.writeHead(404);res.end();return;
  }
  const types = {'.html':'text/html; charset=utf-8','.js':'application/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.svg':'image/svg+xml'};
  res.writeHead(200, {'Content-Type':types[path.extname(name)]});
  res.end(await fs.readFile(path.join(root,name)));
});
await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
const browser = await chromium.launch({channel:'msedge',headless:true});
const origin = `http://127.0.0.1:${server.address().port}`;
const scope = '1'.repeat(64);
function selected(id,version, account=scope) {
  return {avatar_scope:account,avatar_selection_version:version,avatar_status:'ready',avatar_notice:'',avatar:{avatar_id:id,revision:1,frames:Object.fromEntries(['idle','talk_1','talk_2'].map(frame=>[frame,`/avatar/${account}/${id}/${frame}.png?v=${'2'.repeat(64)}`]))}};
}
async function until(predicate) {
  const end = Date.now()+5000;
  while(!predicate()) { if(Date.now()>end) throw new Error('Timed out');await new Promise(resolve=>setTimeout(resolve,10)); }
}
try {
  const page = await browser.newPage({viewport:{width:1280,height:720}});
  const errors = [], external = [];
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*', route=> {
    if(route.request().url().startsWith(origin+'/')) return route.continue();
    external.push(route.request().url());return route.abort();
  });
  await page.addInitScript(() => {
    window.state={type:'state',mode:'idle',tts_model:'Realtime · cedar',tts_status:'계정 설정 확인',memory_enabled:true,memory_status:'ready',memory_pending_count:0,proactive_frequency:'high',gesture:'off',pir:'clear',scene_status:'idle',scene_auto:true,proactive:'움직임 대기',avatar_scope:'1'.repeat(64),avatar_selection_version:0,avatar:null};
    window.WebSocket=class {
      static OPEN=1;readyState=1;
      constructor() {window.fakeSocket=this;setTimeout(()=>this.publish(),10);}
      publish() {this.onmessage?.({data:JSON.stringify(window.state)});}
      send() {} close() {}
    };
  });
  const publish = changes => page.evaluate(value=>{Object.assign(window.state,value);window.fakeSocket.publish();},changes);
  const current = () => page.locator('#sprite').getAttribute('data-avatar');
  const waitAvatar = id => page.waitForFunction(value=>document.querySelector('#sprite').dataset.avatar===value,id);
  await page.goto(origin+'/?diagnostics=1');
  await page.getByText('계정 설정 확인',{exact:true}).waitFor();
  assert.equal(await current(),'default');

  await publish(selected('a'.repeat(32),1));
  await waitAvatar('a'.repeat(32));
  assert.equal(requests.length,3);
  assert.equal(await page.locator('#sprite').evaluate(image=>image.complete&&image.naturalWidth===768),true);
  assert.equal(await page.locator('#sprite').evaluate(image=>getComputedStyle(image).objectFit),'contain');

  // All three frames must decode before the first frame can replace the old set.
  holdIds.add('b'.repeat(32));
  await publish(selected('b'.repeat(32),2));
  await until(()=>held.has('b'.repeat(32)));
  assert.equal(await current(),'a'.repeat(32));
  held.get('b'.repeat(32))();
  await waitAvatar('b'.repeat(32));

  await publish(selected(badId,3));
  await page.getByText('캐릭터 이미지 확인 실패 · 기존 화면 유지',{exact:true}).waitFor();
  assert.equal(await current(),'b'.repeat(32));

  // Same descriptor recovers after a local failure, without any server selection.
  recoverBadImage = true;
  await waitAvatar(badId);
  assert.ok(requests.filter(row=>row.id===badId).length>=4); // Browsers may reuse the two decoded frames.

  // Old image load completion cannot undo an explicit reset to the default.
  holdIds.add('d'.repeat(32));
  await publish(selected('d'.repeat(32),4));
  await until(()=>held.has('d'.repeat(32)));
  await publish({avatar:null,avatar_selection_version:5});
  await waitAvatar('default');
  held.get('d'.repeat(32))();
  await page.waitForTimeout(100);
  assert.equal(await current(),'default');

  await publish(selected('a'.repeat(32),6));
  await waitAvatar('a'.repeat(32));
  await publish({mode:'speaking'});
  await page.waitForFunction(()=>document.querySelector('#sprite').dataset.frame==='talk_2');
  const imageRequests = requests.length;
  await page.waitForTimeout(550);
  assert.equal(requests.length,imageRequests); // Decoded image nodes are reused.
  await publish(selected('e'.repeat(32),7));
  await page.getByText('대화 종료 후 캐릭터 변경',{exact:true}).waitFor();
  assert.equal(await current(),'a'.repeat(32));
  await publish({mode:'listening'});
  assert.equal(await current(),'a'.repeat(32));
  await publish({mode:'idle'});
  await waitAvatar('e'.repeat(32));
  assert.equal(await page.locator('#sprite').getAttribute('data-frame'),'idle');

  await page.emulateMedia({reducedMotion:'reduce'});
  assert.equal(await page.locator('#sprite').evaluate(image=>getComputedStyle(image).animationName),'none');
  await publish({mode:'speaking'});
  await page.waitForTimeout(550);
  assert.equal(await page.locator('#sprite').getAttribute('data-frame'),'talk_1');
  await page.emulateMedia({reducedMotion:'no-preference'});
  await publish({mode:'idle'});

  // Never fetch external paths, even when the bridge state is malformed.
  const bad = selected('f'.repeat(32),8);
  bad.avatar.frames.talk_1='https://untrusted.invalid/image.png';
  await publish(bad);
  assert.equal(await current(),'e'.repeat(32));
  assert.equal(external.length,0);
  await publish(selected('e'.repeat(32),9));
  await waitAvatar('e'.repeat(32));

  for(const [width,height] of [[1280,720],[720,1280],[390,844]]) {
    await page.setViewportSize({width,height});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    const fits=await page.locator('#sprite').evaluate(image=> {
      const a=image.getBoundingClientRect(),b=image.parentElement.getBoundingClientRect();
      return a.left>=b.left&&a.right<=b.right&&a.top>=b.top&&a.bottom<=b.bottom;
    });
    assert.equal(fits,true,`Image fits ${width}x${height}`);
    await page.screenshot({path:path.join(out,`avatar-${width}x${height}.png`),fullPage:true});
  }

  // Identity switch clears existing and outstanding images, including mid-speech.
  holdIds.add('f'.repeat(32));
  await publish(selected('f'.repeat(32),10));
  await until(()=>held.has('f'.repeat(32)));
  await publish({mode:'speaking',avatar_scope:'3'.repeat(64),avatar:null,avatar_selection_version:0});
  await waitAvatar('default');
  held.get('f'.repeat(32))();
  await page.waitForTimeout(100);
  assert.equal(await current(),'default');
  assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
  await fs.writeFile(path.join(out,'avatar-browser-result.json'),JSON.stringify({liveFixtures,viewports:[[1280,720],[720,1280],[390,844]],requests:requests.length,errors,external,paidCalls:0,devicesOpened:false},null,2));
  console.log('Pi avatar: atomic decode, talking/idle swap, reset races, identity isolation, reduced motion, failure/retry and 3 viewports passed.');
} finally {
  for(const resolve of held.values()) resolve();
  await browser.close();
  await new Promise(resolve=>server.close(resolve));
}
