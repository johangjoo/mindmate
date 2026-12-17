/* Local Chromium integration: real window and socket, no capture or conversation.
   --connected only authenticates and loads the exhibition avatar in an idle window.
   --package loads the independently extracted Studio archive. */
const {chromium}=require('../../pc_test_app/node_modules/playwright');
const {spawn}=require('node:child_process');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const output=path.resolve(process.env.MINDMATE_STUDIO_TEST_OUTPUT || 'outputs/t169');
fs.mkdirSync(output,{recursive:true});
const live=process.argv.includes('--connected');
const packaged=process.argv.includes('--package');
(async()=>{
  const child=spawn(path.resolve('.venv/Scripts/python.exe'),['-u','-B','-X','utf8','-c',[
    'import asyncio, tempfile, os, json, sys, zipfile, base64',
    'from pathlib import Path',
    'host=Path.cwd().resolve()',
    'package=tempfile.TemporaryDirectory()',
    ...(packaged?[
      'os.environ["MINDMATE_HOST_ROOT"]=str(host)',
      'with zipfile.ZipFile(Path(os.getenv("MINDMATE_STUDIO_TEST_OUTPUT","outputs/t169"))/"MindMate-Studio.zip") as z: z.extractall(package.name)',
      'os.chdir(Path(package.name)/"MindMateStudio")',
      'sys.path.insert(0, str(Path.cwd()))',
    ]:[]),
    'from mindmate_app.app import product_environment',
    'from mindmate_app.studio import StudioWindow',
    'async def main():',
    '  product_environment()',
    '  with tempfile.TemporaryDirectory() as td:',
    '    w=StudioWindow(Path(td))',
    '    await w.start(0)',
    '    print(w.port, flush=True)',
    ...(live ? ['    await w.serve_window()'] : [
      '    w.update(configured=True,account_ready=True,language_ready=True,tts_model="qwen-1.7b",presence_available=True)',
      '    async def enable(index): w.update(camera_enabled=True,gesture="starting")',
      '    w.camera.enable=enable',
      '    from types import SimpleNamespace',
      '    from unittest.mock import AsyncMock',
      '    w.engine=SimpleNamespace(active=False, config=None, set_wake=lambda enabled:w.update(wake_enabled=enabled,wake_status="ready" if enabled else "off"))',
      '    w.task=SimpleNamespace(done=lambda:False)',
      '    w.scene=SimpleNamespace(toggle=lambda enabled:w.update(auto_enabled=enabled),stop=AsyncMock(side_effect=lambda:w.update(auto_enabled=False)))',
      '    while line:=await asyncio.to_thread(sys.stdin.readline):',
      '      data=json.loads(line)',
      '      if "jpeg" in data:',
      '        frame=base64.b64decode(data.pop("jpeg"))',
      '        w.camera.studio_preview=lambda:frame',
      '      for kind,text in data.pop("events",[]): w.studio_event(kind,text)',
      '      w.update(**data)',
      '    await w.close()'
    ]),
    'try: asyncio.run(main())',
    'finally: os.chdir(host); package.cleanup()',
  ].join('\n')],{windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exited=new Promise(resolve=>child.once('exit',resolve));
  let browser;
  try{
    const port=await new Promise((resolve,reject)=>{
      child.stdout.once('data',chunk=>resolve(Number(chunk.toString().trim())));
      child.once('exit',()=>reject(new Error('Window failed')));
    });
    assert(port>0);
    browser=await chromium.launch({channel:'chrome',headless:true});
    const page=await browser.newPage({viewport:{width:1366,height:768},reducedMotion:'reduce'});
    const send=data=>child.stdin.write(JSON.stringify(data)+'\n');
    const errors=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('console',msg=>{if(msg.type()==='error')errors.push(msg.text().slice(0,140))});
    page.setDefaultTimeout(12000);
    const shot=async name=>{
      await page.waitForTimeout(180);
      await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
    };
    await page.goto('http://127.0.0.1:'+port+'/');
    await page.locator('#vision').waitFor();
    await page.locator('#network.online').waitFor({timeout:live?22000:4000});
    if(live) await page.locator('#sprite[data-custom]').waitFor();
    assert.deepEqual(await page.evaluate(()=>[snapshot.wake_enabled,snapshot.camera_enabled,snapshot.auto_enabled,snapshot.mode]),[false,false,false,'idle']);
    assert.equal(await page.evaluate(()=>snapshot.memory_enabled),false);
    assert.match(await page.textContent('#memoryStatus'),/기존 기억 사용/);
    assert.equal(await page.getAttribute('#resetRehearsal','aria-label'),'알림 시연');
    await page.locator('#resetRehearsal').click();
    assert.equal(await page.inputValue('#rehearsalTitle'),'보고서 제출');
    assert.equal(await page.inputValue('#rehearsalDue'),'13:00');
    assert.equal(await page.locator('#rehearsalDialog input[type="checkbox"]').count(),0);
    await shot(live?'Studio-registration':'registration-test');
    await page.locator('#confirmRehearsal').click();
    await page.locator('#rehearsalMode').filter({hasText:'12:40'}).waitFor();
    await page.locator('#pending').filter({hasText:'보고서 제출'}).waitFor();
    await page.locator('#resetRehearsal:enabled').waitFor();
    await page.locator('#resetRehearsal').blur();
    assert.equal(await page.evaluate(()=>snapshot.memory_enabled),false);
    if(live) await shot('Studio-rehearsal');
    else {
      await page.locator('#settings').click();
      assert(await page.locator('#frequency').isDisabled());
      await page.locator('#memory').check();
      await page.waitForFunction(()=>snapshot.memory_enabled);
      assert.match(await page.textContent('#memoryStatus'),/전시 계정/);
      await page.keyboard.press('Escape');
    }
    await page.locator('#resetRehearsal').click();
    await page.fill('#rehearsalTitle','케이크 수령');
    await page.fill('#rehearsalDue','00:10');
    await page.locator('#confirmRehearsal').click();
    await page.locator('#pending').filter({hasText:'케이크 수령'}).waitFor();
    assert((await page.textContent('#rehearsalMode')).includes('23:50'));
    assert.deepEqual(await page.evaluate(()=>[snapshot.auto_enabled,snapshot.memory_enabled]),[false,!live]);
    await page.locator('#settings').click();
    assert.match(await page.textContent('#rehearsalInfo'),/케이크 수령 · 00:10/);
    await page.locator('#leaveRehearsal').click();
    await page.locator('#confirmRehearsal').click();
    await page.waitForFunction(()=>snapshot.rehearsal_revision===3 && !snapshot.rehearsal_active);
    assert.equal(await page.evaluate(()=>snapshot.memory_enabled),!live);
    assert(await page.locator('#rehearsalMode').isHidden());
    if(!live){
      await page.locator('#settings').click();
      await page.locator('#memory').uncheck();
      await page.waitForFunction(()=>!snapshot.memory_enabled);
      await page.keyboard.press('Escape');
    }
    console.log('Account save toggle · temporary reminder · midnight · restore account schedule OK');
    if(live){
      await page.setViewportSize({width:1920,height:1080});
      await shot('MindMate-Studio');
      console.log('Exhibition avatar + connected idle screen OK');
    }else{
      await shot('idle');
      await page.locator('#settings').click();
      assert(await page.locator('#drawer').isVisible());
      assert.equal(await page.textContent('#voice'),'Qwen3-TTS 1.7B');
      assert(await page.locator('#wakeCheck').isHidden());
      await page.keyboard.press('Escape');
      await page.locator('#fullscreen').click();
      await page.waitForFunction(()=>!!document.fullscreenElement);
      await page.locator('#fullscreen').click();
      await page.waitForFunction(()=>!document.fullscreenElement);
      await page.locator('#wake').click();
      await page.locator('#wake[aria-pressed=true]').waitFor();
      await page.locator('#powerCamera').click();
      await page.locator('#camera[aria-pressed=true]').waitFor();
      const jpeg=await page.evaluate(()=>{
        // A visibly labeled synthetic frame, never shipped in the app.
        const canvas=document.createElement('canvas');
        canvas.width=640;canvas.height=480;
        const ctx=canvas.getContext('2d');
        const bg=ctx.createLinearGradient(0,0,600,460);
        bg.addColorStop(0,'#566d8b');bg.addColorStop(1,'#92a1bf');ctx.fillStyle=bg;
        ctx.fillRect(0,0,640,480);
        ctx.fillStyle='#263d5e';ctx.beginPath();ctx.arc(320,180,77,0,Math.PI*2);ctx.fill();
        ctx.beginPath();ctx.ellipse(320,480,178,200,0,0,Math.PI*2);ctx.fill();
        ctx.translate(640,0);ctx.scale(-1,1);
        ctx.fillStyle='#e6eefb';ctx.font='22px sans-serif';ctx.textAlign='center';ctx.fillText('테스트 영상',320,408);
        return canvas.toDataURL('image/jpeg').split(',')[1];
      });
      send({jpeg,wake_label:'별빛아',gesture:'ready',studio_people:1});
      await page.locator('#cameraFeed:visible').waitFor();
      assert(await page.locator('#analyze').isEnabled());
      send({events:[['wake','별빛']]});
      await page.getByText('별빛',{exact:true}).waitFor();
      assert(await page.locator('#recognized').isHidden());
      send({events:[['wake','별빛아'],['wake_match','별빛아']],mode:'connecting',wake_status:'off'});
      await page.locator('#recognized').waitFor();
      send({mode:'speaking',events:[['user','어제 공부 어디까지 했더라?'],['assistant','어제는 이진 탐색 트리까지 공부했어. 오늘은 균형 트리부터 이어서 볼까?']]});
      await page.locator('#assistantText').filter({hasText:'균형 트리'}).waitFor();
      await shot('captions-test');
      send({studio_stop_progress:.63,gesture:'open',studio_hand:true});
      await page.getByText('손바닥 63%').waitFor();
      send({studio_stop_progress:1,studio_stop:true,gesture:'stop',studio_stop_applied:true,mode:'listening'});
      await page.getByText('중단 신호 전달').waitFor();
      await shot('stop-test');
      await page.keyboard.press('c');
      await page.locator('#wakeResult').waitFor({state:'hidden'});
      assert.equal(await page.locator('#assistantText').textContent(),'응답 대기');
      send({mode:'idle',gesture:'ready',studio_hand:false,studio_stop_progress:0,studio_stop:false,studio_stop_applied:false});
      await page.locator('#reminders').click();
      await page.locator('#reminders[aria-checked=true]').waitFor();
      await page.locator('#reminders').blur();
      send({proactive:'사진 수집 중',studio_task:'보고서 제출',studio_due_time:'13:00:00',
        scene_status:'collecting',scene_progress:{count:2,target:3},scene_judgement:{threshold:.55}});
      await page.getByText('사진 수집 2 / 3').waitFor();
      const judgement={attention:'FOCUSED',score:.41,threshold:.55,action_ready:false,reason:'집중 중'};
      send({scene_status:'complete',scene_observation:'writing report',studio_intent:'CONTINUING_ACTIVITY',studio_evidence:'hands on keyboard',scene_judgement:judgement,proactive:'집중 중'});
      await page.locator('#decision').filter({hasText:'보류'}).waitFor();
      await shot('hold-test');
      send({scene_status:'complete',scene_observation:'checking phone',studio_intent:'TAKING_BREAK',studio_evidence:'relaxed posture on chair',
        scene_judgement:{attention:'CASUAL',score:.84,threshold:.55,action_ready:true},proactive:'알림 준비'});
      await page.getByText('장면 조건 충족').waitFor();
      send({scene_status:'cancelled',scene_observation:'',scene_judgement:{threshold:.55},mode:'connecting',proactive:'대화 중'});
      send({mode:'speaking',events:[['assistant','오늘 1시까지 보고서 제출한다고 했잖아. 혹시 제출했어?']]});
      await page.getByText('직전 분석').waitFor();
      await page.getByText('0.84',{exact:true}).waitFor();
      for (const [width,height] of [[1366,768],[1920,1080],[1280,720],[1200,900],[1024,600],[800,480],[390,844]]) {
        await page.setViewportSize({width,height});
        await shot('scene-test-'+width);
        const issues=await page.evaluate(()=>{
          const issues=[];
          for(const id of ['home','vision','captions','talk','wake','interrupt','phase','userText','assistantText','palm','pending','decision','analyze','settings','reminders']){
            const el=document.getElementById(id),b=el.getBoundingClientRect();
            if(!b.width||!b.height||b.left<0||b.right>innerWidth+.1||b.top<0||b.bottom>innerHeight+.1) issues.push([id,b.toJSON()]);
          }
          return issues;
        });
        assert.deepEqual(issues,[],'Offscreen elements '+width+' '+JSON.stringify(issues));
      }
      await page.setViewportSize({width:1366,height:768});
      await page.keyboard.press('h');assert(await page.locator('#talk').isHidden());
      await shot('focus-test');
      await page.keyboard.press('h');assert(await page.locator('#talk').isVisible());
      send({camera_enabled:false,auto_enabled:false,mode:'idle',gesture:'off',events:[['assistant','긴 문장 테스트. '.repeat(80)+'마지막 줄.']]});
      await page.locator('#cameraFeed').waitFor({state:'hidden'});
      assert.equal(await page.locator('#due').textContent(),'');
      assert.equal(await page.locator('#score').textContent(),'—');
      assert(await page.locator('#assistantText').evaluate(el=>el.scrollHeight-el.scrollTop<=el.clientHeight+1));
      assert.equal(await page.locator('#cameraFeed').evaluate(el=>el.getContext('2d').getImageData(0,0,1,1).data[3]),0);
      console.log('Studio window · camera JPEG · captions · STOP · scene · full screen · responsive layout OK');
    }
    assert.deepEqual(errors,[]);
  }finally{
    if(browser)await browser.close();
    child.stdin.end();
    const timeout=setTimeout(()=>child.kill(),7000);
    const code=await exited;
    clearTimeout(timeout);
    assert.equal(code,0,'App did not shut down cleanly');
  }
})().catch(e=>{console.error(e);process.exitCode=1});
