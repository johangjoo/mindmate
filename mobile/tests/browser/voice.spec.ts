import { test, expect } from '@playwright/test';

const realtimeVoices = ['alloy','ash','ballad','coral','echo','sage','shimmer','verse','marin','cedar'];

test('register, confirm transcript, save personal or Realtime selections and delete an unused voice', async ({page}) => {
  const voiceId = 'a'.repeat(32), voiceName = '테스트 목소리';
  const audio = Buffer.from([82,73,70,70,0,0,0,0,87,65,86,69]);
  let voice: any = null, preference: any = null, polls = 0, version = 0;
  const settingsWrites: unknown[] = [];
  const snapshot = () => ({preference,version,realtime_voices:realtimeVoices});
  await page.route('**/api/v1/**', async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname.replace('/api/v1/', '');
    let data: unknown = null;
    if (path === 'auth') data = {authenticated:true};
    if (path === 'profile') data = {userId:'fixture',userName:'fixture'};
    if (path === 'capabilities') data = {schemaAvailable:true,voices:true,voiceSettings:true};
    if (path === 'facts') data = [];
    if (path === 'voices' && req.method() === 'GET') {
      if (voice?.status === 'processing' && ++polls >= 2) voice = {...voice,status:'review',transcript:'추출 대사'};
      data = {voices:voice?[voice]:[],selection:preference?.mode === 'custom' ? preference : null,limits:{max_voices:5},...snapshot()};
    }
    if (path === 'voices' && req.method() === 'POST') {
      expect(req.postDataBuffer()).toEqual(audio);
      expect(req.headers()['content-type']).toBe('application/octet-stream');
      expect(url.searchParams.get('name')).toBe(voiceName);
      voice = {voice_id:voiceId,name:voiceName,status:'processing',transcript:'',revision:0}; data=voice;
    }
    if (path === 'voices/'+voiceId && req.method() === 'PATCH') {
      expect(req.postDataJSON()).toEqual({transcript:'확인한 대사'});
      voice={...voice,transcript:'확인한 대사',revision:1,status:'ready'}; data=voice;
    }
    expect(path).not.toBe('voices/selection');
    if (path === 'voices/preferences' && req.method() === 'PUT') {
      const body = req.postDataJSON();
      expect(body.expected_version).toBe(version);
      preference = body.preference; settingsWrites.push(preference); version++;
      data = snapshot();
    }
    if (path === 'voices/'+voiceId && req.method() === 'DELETE') {
      expect(req.postDataJSON()).toEqual({confirm:true}); expect(preference.mode).toBe('realtime'); voice=null; data={deleted:true};
    }
    await route.fulfill({json:{success:true,data}});
  });
  await page.goto('/'); await page.getByRole('button',{name:'설정',exact:true}).click();
  const cards = page.locator('.app-main article');
  await expect(cards.nth(0)).toContainText('사용자 ID');
  await expect(page.getByText('목소리 선택',{exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  const toggle = page.getByText('목소리 선택',{exact:true});
  await expect(cards.nth(0)).toContainText('목소리 선택');
  await expect(cards.nth(1)).toContainText('목소리 등록·관리');
  await toggle.click();
  await expect(cards.nth(0)).toContainText('목소리 미선택');
  await page.getByRole('button',{name:'개인 목소리',exact:true}).click();
  await expect(page.getByText('대사 확인을 마친 목소리가 없습니다.')).toBeVisible();
  const save = page.getByRole('button',{name:'목소리 설정 저장',exact:true});
  await expect(save).toBeDisabled();
  await page.getByText('목소리 등록·관리',{exact:true}).click();
  await page.getByRole('button',{name:'목소리 등록',exact:true}).click();
  let dialog = page.getByRole('dialog',{name:'목소리 등록'});
  await dialog.getByLabel('음성 파일').setInputFiles({name:'sample.wav',mimeType:'audio/wav',buffer:audio});
  await dialog.getByLabel('목소리 이름').fill(voiceName);
  await dialog.getByRole('button',{name:'등록',exact:true}).click();
  let item = page.getByRole('region',{name:'목소리 '+voiceName});
  await expect(item).toContainText('대사 분석 중');
  await item.getByRole('button',{name:'대사 확인'}).click();
  dialog=page.getByRole('dialog',{name:'대사 확인'});
  await expect(dialog.getByLabel('대사',{exact:true})).toHaveValue('추출 대사');
  await dialog.getByLabel('대사',{exact:true}).fill('확인한 대사');
  await dialog.getByRole('button',{name:'대사 저장'}).click();
  await page.getByRole('radio',{name:voiceName,exact:true}).check();
  expect(settingsWrites).toEqual([]);
  await expect(item.getByRole('button',{name:'삭제'})).toBeEnabled();
  await toggle.click(); await toggle.click();
  await expect(page.getByRole('radio',{name:voiceName,exact:true})).toBeChecked();
  await save.click();
  await expect(item).toContainText('선택됨');
  expect(settingsWrites).toEqual([{mode:'custom',voice_id:voiceId,revision:1,tts_model:'qwen-1.7b'}]);
  await expect(item.getByRole('button',{name:'삭제'})).toBeDisabled();
  await page.getByRole('button',{name:'기본 목소리',exact:true}).click();
  await expect(page.getByRole('radiogroup',{name:'Realtime 목소리'}).getByRole('radio')).toHaveCount(10);
  await expect(page.getByRole('button',{name:'기기 기본값',exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Realtime',exact:true})).toHaveCount(0);
  await page.getByRole('radio',{name:'Marin',exact:true}).check();
  await expect(item.getByRole('button',{name:'삭제'})).toBeDisabled();
  expect(settingsWrites).toHaveLength(1);
  await save.click();
  await expect(item.getByRole('button',{name:'삭제'})).toBeEnabled();
  expect(settingsWrites[1]).toEqual({mode:'realtime',voice:'marin'});
  await item.getByRole('button',{name:'삭제'}).click();
  await page.getByRole('dialog',{name:'목소리 삭제'}).getByRole('button',{name:'취소'}).click();
  await expect(item).toContainText(voiceName);
  await item.getByRole('button',{name:'삭제'}).click();
  await page.getByRole('dialog',{name:'목소리 삭제'}).getByRole('button',{name:'삭제',exact:true}).click();
  await expect(page.getByText('등록된 목소리가 없습니다.')).toBeVisible();
  await expect(page.getByRole('radio',{name:'Marin',exact:true})).toBeChecked();
  await expect(save).toBeDisabled();
  expect(settingsWrites).toHaveLength(2);
});

test('preview never saves; a failed save keeps the draft and a stale version can reload the committed voice', async ({page}) => {
  let stored = 'echo', version = 1, failOnce = true;
  const writes: string[] = [];
  await page.addInitScript(() => {
    const audio = { played:[] as string[], stopped:[] as string[] };
    Object.assign(window, {previewFixture:audio});
    // Mock the constructor as well. Native Audio(url) preloads the optional
    // sample and may fire an error before the test can click the stop button.
    Object.assign(window, {Audio: class {
      src: string;
      constructor(url: string) { this.src = new URL(url, location.href).href; }
      play() { audio.played.push(this.src); return Promise.resolve(); }
      pause() { audio.stopped.push(this.src); }
      removeAttribute(name: string) { if (name === 'src') this.src = ''; }
      load() {}
    }});
  });
  await page.route('**/api/v1/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname.slice('/api/v1/'.length);
    let data: unknown = [];
    if (path === 'auth') data = {authenticated:true};
    if (path === 'profile') data = {userId:'fixture',userName:'fixture'};
    if (path === 'capabilities') data = {schemaAvailable:true,voices:true,voiceSettings:true};
    const snapshot = () => ({version,preference:{mode:'realtime',voice:stored},realtime_voices:realtimeVoices});
    if (path === 'voices') data = {...snapshot(),voices:[],selection:null,limits:{max_voices:5}};
    if (req.method() === 'PUT') {
      expect(path).toBe('voices/preferences');
      const body = req.postDataJSON();
      writes.push(body.preference.voice);
      if (failOnce) {
        failOnce=false;
        return route.fulfill({status:502,json:{success:false,message:'서버 연결 실패'}});
      }
      if (body.expected_version !== version) return route.fulfill({status:409,json:{success:false,message:'다른 기기에서 변경되었습니다.'}});
      stored = body.preference.voice; version++; data = snapshot();
    }
    await route.fulfill({json:{success:true,data}});
  });
  await page.goto('/'); await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await page.getByText('목소리 선택',{exact:true}).click();
  await expect(page.getByRole('radio',{name:'Echo',exact:true})).toBeChecked();
  await page.getByRole('button',{name:'Cedar 미리 듣기'}).click();
  await expect(page.getByRole('button',{name:'Cedar 재생 중지'})).toBeVisible();
  await page.getByRole('button',{name:'Ash 미리 듣기'}).click();
  await expect(page.getByRole('button',{name:'Cedar 미리 듣기'})).toBeVisible();
  await page.getByRole('button',{name:'Ash 재생 중지'}).click();
  const playback = await page.evaluate(() => (window as unknown as {previewFixture:{played:string[];stopped:string[]}}).previewFixture);
  expect(playback.played.map(url=>new URL(url).pathname)).toEqual(['/voice-previews/cedar.mp3','/voice-previews/ash.mp3']);
  expect(playback.stopped.map(url=>new URL(url).pathname)).toEqual(['/voice-previews/cedar.mp3','/voice-previews/ash.mp3']);
  await expect(page.getByRole('radio',{name:'Echo',exact:true})).toBeChecked();
  await page.getByRole('radio',{name:'Marin',exact:true}).check();
  expect(writes).toEqual([]);
  const save = page.getByRole('button',{name:'목소리 설정 저장'});
  await save.click();
  await expect(page.getByRole('alert')).toContainText('서버 연결 실패');
  await expect(page.getByRole('radio',{name:'Marin',exact:true})).toBeChecked();
  expect(stored).toBe('echo');
  stored = 'sage'; version++;
  await save.click();
  await expect(page.getByRole('alert')).toContainText('다른 기기에서 변경되었습니다.');
  await page.getByRole('button',{name:'저장된 설정 다시 불러오기'}).click();
  await expect(page.getByRole('radio',{name:'Sage',exact:true})).toBeChecked();
  await expect(save).toBeDisabled();
  await page.getByRole('radio',{name:'Cedar',exact:true}).check();
  await save.click();
  await expect(page.getByText('목소리 설정 저장 완료')).toBeVisible();
  await page.reload(); await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await page.getByText('목소리 선택',{exact:true}).click();
  await expect(page.getByRole('radio',{name:'Cedar',exact:true})).toBeChecked();
  await expect(save).toBeDisabled();
  expect(writes).toEqual(['marin','marin','cedar']);
});

for (const player of ['native', 'webaudio'] as const) test('personal preview retries blocked '+player+' playback and cancels without saving', async ({page}) => {
  const first = 'a'.repeat(32), second = 'b'.repeat(32);
  const mediaPath='voices/previews/'+'d'.repeat(48);
  const clips: string[] = [], writes: string[] = [];
  const stored = {mode:'custom',voice_id:first,revision:3,tts_model:'qwen-1.7b'};
  const voice = (voice_id: string, name: string, revision: number, status = 'ready') =>
    ({voice_id, name, revision, status, transcript:''});
  let releasePending: (() => void) | undefined;
  await page.addInitScript(player => {
    const fixture = {played:[] as string[], aborted:[] as string[], reads:[] as string[], resumes:0};
    Object.assign(window, {personalFixture:fixture});
    const fetcher = window.fetch;
    window.fetch = (input, init) => {
      const url = String(input);
      if (url.includes('/preview?')) init?.signal?.addEventListener('abort', () => fixture.aborted.push(url), {once:true});
      if (url.includes('/voices/previews/')) fixture.reads.push(String(init?.credentials));
      return fetcher(input, init);
    };
    Object.defineProperty(window, 'Audio', {configurable:true, value:class {
      constructor(readonly src: string) {}
      async play() {
        fixture.played.push(this.src);
        if (fixture.played.length===1) throw new DOMException('Tap required','NotAllowedError');
      }
      pause() {}
      removeAttribute() {}
      load() {}
    }});
    Object.defineProperty(window,'webkitAudioContext',{configurable:true,value:undefined});
    Object.defineProperty(window,'AudioContext',{configurable:true,value:player !== 'webaudio' ? undefined : class {
      state='suspended';
      async resume() {
        fixture.resumes++;
        if (fixture.resumes !== 2) this.state='running';
      }
      async close() { this.state='closed'; }
      async decodeAudioData(bytes:ArrayBuffer) {
        if (new Uint8Array(bytes)[0]!==82) throw Error('Unexpected audio');
        return {};
      }
      createBufferSource() {
        return {start:()=>fixture.played.push('Web Audio'),stop(){},connect(){},disconnect(){}};
      }
    }});
  }, player);
  await page.route('**/api/v1/**', async route => {
    const req=route.request(), url=new URL(req.url()), path=url.pathname.slice('/api/v1/'.length);
    let data:unknown = [];
    if (path==='auth') data={authenticated:true};
    if (path==='profile') data={userId:'fixture',userName:'Fixture'};
    if (path==='capabilities') data={schemaAvailable:true,voices:true,voiceSettings:true,personalVoicePreview:true};
    if (path==='voices') data={voices:[voice(first,'첫째',3),voice(second,'둘째',7),voice('c'.repeat(32),'대기',1,'review')],
      preference:stored,selection:stored,version:4,realtime_voices:realtimeVoices,limits:{max_voices:5}};
    if (path.endsWith('/preview')) {
      clips.push(path+url.search);
      expect(req.method()).toBe('POST');
      expect(req.headers()['x-mindmate-request']).toBe('1');
      if (clips.length===1) return route.fulfill({status:503, json:{success:false}});
      if (path.includes(second)) {
        await new Promise<void>(resolve=>{releasePending=resolve;});
        return route.abort().catch(()=>{});
      }
      return route.fulfill({json:{success:true,data:{url:'/api/v1/'+mediaPath,expires_at:Date.now()+120000}}});
    }
    if (path===mediaPath) return route.fulfill({contentType:'audio/wav',body:Buffer.from('RIFF')});
    if (req.method()!=='GET') writes.push(path);
    await route.fulfill({json:{success:true,data}});
  });
  await page.goto('/'); await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  const toggle=page.getByText('목소리 선택',{exact:true});
  await toggle.click();
  const save=page.getByRole('button',{name:'목소리 설정 저장'});
  await expect(save).toBeDisabled();
  await expect(page.getByRole('button',{name:'대기 미리 듣기'})).toHaveCount(0);
  await page.getByRole('radio',{name:'둘째'}).check();
  const preview=page.getByRole('button',{name:'첫째 미리 듣기',exact:true});
  await preview.click(); await expect(page.getByRole('alert')).toContainText('첫째 미리 듣기 실패');
  await preview.click();
  await page.getByRole('button',{name:'첫째 재생',exact:true}).click();
  await expect(page.getByRole('button',{name:'첫째 재생 중지'})).toBeVisible();
  const playback = await page.evaluate(()=> (window as unknown as {personalFixture:{played:string[];reads:string[]}}).personalFixture);
  expect(playback.played).toEqual(player==='webaudio' ? ['Web Audio'] : Array(2).fill('/api/v1/'+mediaPath));
  expect(playback.reads).toEqual(player==='webaudio' ? ['same-origin','same-origin'] : []);
  expect(clips).toEqual(Array(2).fill('voices/'+first+'/preview?revision=3'));
  await expect(page.getByRole('radio',{name:'둘째'})).toBeChecked(); await expect(save).toBeEnabled();
  await page.getByRole('button',{name:'둘째 미리 듣기'}).click();
  try {
    await expect.poll(()=>!!releasePending).toBe(true);
    await expect(page.getByRole('button',{name:'둘째 미리 듣기 취소'})).toBeVisible();
    await toggle.click();
    await expect.poll(()=>page.evaluate(()=> (window as unknown as {personalFixture:{aborted:string[]}}).personalFixture.aborted.some(s=>s.endsWith('revision=7')))).toBe(true);
  } finally { releasePending?.(); }
  expect(writes).toEqual([]);
});

test('microphone permission cancellation releases the track and recording uploads the captured bytes', async ({page}) => {
  let uploads = 0;
  await page.addInitScript(() => {
    const fixture = {stops: 0, grant() {}};
    Object.assign(window, {micFixture: fixture});
    Object.defineProperty(navigator, 'mediaDevices', {configurable:true, value:{
      getUserMedia: () => new Promise(resolve => {
        fixture.grant = () => resolve({getTracks:() => [{stop:() => { fixture.stops += 1; }}]});
      }),
    }});
    Object.defineProperty(window, 'MediaRecorder', {configurable:true, value:class {
      static isTypeSupported(type:string) { return type === 'audio/mp4'; }
      state = 'inactive'; mimeType = 'audio/mp4';
      ondataavailable = (_: {data: Blob}) => {}; onstop = () => {};
      start() { this.state = 'recording'; }
      stop() {
        this.state = 'inactive';
        this.ondataavailable({data:new Blob([new Uint8Array([0,240,1,128])], {type:this.mimeType})});
        this.onstop();
      }
    }});
  });
  await page.route('**/api/v1/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname.slice('/api/v1/'.length);
    let data: unknown = null;
    if (path === 'auth') data = {authenticated:true};
    if (path === 'profile') data = {userId:'fixture',userName:'fixture'};
    if (path === 'capabilities') data = {schemaAvailable:true,voices:true};
    if (path === 'facts') data = [];
    if (path === 'voices' && req.method() === 'GET') data = {voices:[],selection:null,limits:{max_voices:5}};
    if (path === 'voices' && req.method() === 'POST') {
      expect(req.postDataBuffer()).toEqual(Buffer.from([0,240,1,128])); uploads++;
    }
    await route.fulfill({json:{success:true,data}});
  });
  await page.goto('/'); await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await page.getByText('목소리 등록·관리',{exact:true}).click();
  const open = page.getByRole('button',{name:'목소리 등록',exact:true});
  const dialog = page.getByRole('dialog',{name:'목소리 등록'});
  const grant = () => page.evaluate(() => (window as unknown as {micFixture:{grant():void}}).micFixture.grant());
  const stops = () => page.evaluate(() => (window as unknown as {micFixture:{stops:number}}).micFixture.stops);
  await open.click();
  await dialog.getByRole('button',{name:'녹음 시작'}).click();
  await expect(dialog.getByRole('button',{name:'마이크 권한 확인 중'})).toBeDisabled();
  await dialog.getByRole('button',{name:'취소'}).click(); await grant();
  await expect.poll(stops).toBe(1);
  await open.click(); await dialog.getByLabel('목소리 이름').fill('테스트 녹음');
  await dialog.getByRole('button',{name:'녹음 시작'}).click(); await grant();
  await dialog.getByRole('button',{name:/녹음 종료 · [3-9]초/}).click();
  await expect.poll(stops).toBe(2);
  await expect(dialog.getByLabel('등록할 음성 미리 듣기')).toBeVisible();
  await dialog.getByRole('button',{name:'등록',exact:true}).click();
  await expect(dialog).toBeHidden(); expect(uploads).toBe(1);
});
