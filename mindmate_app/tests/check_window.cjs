/* A real product window with no capture and no session, or an isolated mock socket.
   Run from the repository root: node mindmate_app/tests/check_window.cjs */
const {chromium} = require('../../pc_test_app/node_modules/playwright');
const {spawn} = require('node:child_process');
const fs = require('node:fs'), path = require('node:path'), assert = require('node:assert/strict');
(async()=>{
  const live = process.argv.includes('--connected');
  const bundled = process.argv.includes('--package');
  const output = path.resolve(process.env.MINDMATE_WINDOW_TEST_OUTPUT || 'outputs/t137');
  fs.mkdirSync(output, {recursive:true});
  const child=spawn(path.resolve('.venv/Scripts/python.exe'),['-u','-B','-c',[
    'import asyncio, tempfile, sys',
    'from pathlib import Path',
    ...(bundled?[
      'import os, sys, zipfile',
      'host=Path.cwd().resolve()',
      'os.environ["MINDMATE_HOST_ROOT"]=str(host)',
      'tmp=tempfile.TemporaryDirectory()',
      'with zipfile.ZipFile(host/"outputs/t137/MindMate-Notebook.zip") as z: z.extractall(tmp.name)',
      'os.chdir(Path(tmp.name)/"MindMateProduct")',
      'sys.path.insert(0, str(Path.cwd()))',
      'import mindmate_app',
      'assert mindmate_app.ROOT==Path.cwd() and mindmate_app.HOST==host',
      'from mindmate_app.configuration import load_product_config',
      'import console_session, tools, proactive.pi_runtime, session_prompt',
      'assert Path(tools.__file__).resolve().is_relative_to(Path.cwd())',
    ]:[]),
    'from mindmate_app.app import ProductWindow,product_environment',
    'async def main():',
    '  product_environment()',
    '  with tempfile.TemporaryDirectory() as td:',
    '    w=ProductWindow(Path(td))',
    '    await w.start(0)',
    '    print(w.port, flush=True)',
    live?'    await w.serve_window()':'    await asyncio.to_thread(sys.stdin.readline);await w.close()',
    'try: asyncio.run(main())',
    bundled?'finally: os.chdir(host);tmp.cleanup()':'finally: pass',
  ].join('\n')],{windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exited=new Promise(resolve=>child.once('exit',resolve));
  let browser;
  try {
    const port=await new Promise((resolve,reject)=>{
      child.stdout.once('data',data=>resolve(Number(data.toString().trim())));
      child.once('exit',()=>reject(new Error('window failed')));
    });
    assert(port>0);
    browser=await chromium.launch({channel:'chrome',headless:true});
    const page=await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce'});
    const errors=[], sent=[];
    let active;
    page.on('pageerror',error=>errors.push(error.message));
    page.on('console',msg=>{if (msg.type()==='error')errors.push(msg.text().slice(0,145))});
    const s={type:'state',configured:true,account_ready:true,account_status:'인증 확인',
        language_ready:true,memory_enabled:true,camera_enabled:false,tts_model:'qwen-1.7b',
        wake_enabled:false,mode:'idle',gesture:'off',presence_available:true};
    if(!live)await page.routeWebSocket('**/ws',ws=>{
      active=ws;const send=()=>ws.send(JSON.stringify(s));send();
      ws.onMessage(data=>{
        const a=JSON.parse(data);sent.push(a.type);
        if(a.type==='wake'){s.wake_enabled=a.enabled;s.wake_status=a.enabled?'ready':'off';s.wake_model='Zipformer 174M'}
        if(a.type==='wake_check')s.wake_testing=a.enabled;
        if(a.type==='camera'){s.camera_enabled=a.enabled;s.gesture=a.enabled?'starting':'off'}
        if(a.type==='start')s.mode='speaking';
        if(a.type==='stop')s.mode='listening';
        if(a.type==='end')s.mode='idle';
        if(a.type==='set_memory_enabled')s.memory_enabled=a.enabled;
        send();
      });
    });
    await page.goto('http://127.0.0.1:'+port+'/');
    page.setDefaultTimeout(14000);
    await page.getByText('연결됨',{exact:true}).first().waitFor();
    if(live)await page.locator('#sprite[data-custom]').waitFor();
    const shot=async name=>{await page.waitForTimeout(180);await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'})};
    const prefix=live?'product':'default';
    await shot(prefix);
    await page.locator('#settings').click();
    await page.locator('#drawer[open]').waitFor();
    if(!live){
      assert.equal(await page.textContent('#voice'),'Qwen3-TTS 1.7B');
      assert(await page.locator('#wakeCheck').isDisabled());
      await page.locator('#memory').click();
      await page.locator('#memoryStatus').filter({hasText:'저장하지 않습니다'}).waitFor();
    }
    await shot(prefix+'-settings');
    await page.keyboard.press('Escape');
    await page.locator('#settings').blur();
    for(const [width,height] of [[1366,768],[800,480],[390,844]]){
      await page.setViewportSize({width,height});
      await shot(prefix+'-'+width);
      const boxes=await page.locator('#wake,#talk,#camera').evaluateAll(els=>els.map(el=>el.getBoundingClientRect().toJSON()));
      assert(boxes.every(b=>b.x>=0&&b.y>0&&b.right<=width&&b.bottom<=height-20));
    }
    if(!live){
      await page.setViewportSize({width:1280,height:720});
      await page.locator('#wake').click();await page.locator('#wake[aria-pressed=true]').waitFor();
      await page.locator('#settings').click();
      await page.locator('#wakeModel').filter({hasText:'Zipformer 174M'}).waitFor();
      await page.locator('#wakeCheck').click();
      await page.locator('#wakeCheck').filter({hasText:'확인 종료'}).waitFor();
      assert(await page.locator('#talk').isDisabled());
      await page.locator('#wakeCheck').click();
      await page.locator('#talk:enabled').waitFor();
      await page.keyboard.press('Escape');
      await page.locator('#camera').click();await page.locator('#camera[aria-pressed=true]').waitFor();
      await page.locator('#talk').click();await page.locator('#interrupt').waitFor();
      await shot('speech-control');
      await page.locator('#interrupt').click();
      await page.locator('#home[data-mode=listening]').waitFor();
      await page.locator('#talk').click();
      await page.locator('#home[data-mode=idle]').waitFor();
      assert.deepEqual(sent,['set_memory_enabled','wake','wake_check','wake_check','camera','start','stop','end']);
      active.close();await page.locator('#talk:disabled').waitFor();
      await page.locator('#talk:enabled').waitFor();
      await page.locator('#fullscreen').click();
      await page.waitForFunction(()=>!!document.fullscreenElement);
      await page.locator('#fullscreen').click();
      await page.waitForFunction(()=>!document.fullscreenElement);
    }
    assert.deepEqual(errors,[]);
    console.log(live?'Exhibition profile · health and 3 verified PNGs':'Mock controls · STOP · fullscreen · reconnect','OK');
  }finally{
    if(browser)await browser.close();
    child.stdin.end();
    const deadline=setTimeout(()=>child.kill(),6000);
    const code=await exited;
    clearTimeout(deadline);
    assert.equal(code,0,'App did not shut down cleanly');
  }
})().catch(e=>{console.error(e);process.exitCode=1});
