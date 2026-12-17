import { test, expect, type Page, type Route } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const avatarId = 'a'.repeat(32);
const oldId = 'b'.repeat(32);
const image = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jgXYAAAAASUVORK5CYII=', 'base64');
// Optional local generated outputs for visual review; never committed or sent to an image API.
const previewImages = Object.fromEntries(['idle','talk_1','talk_2'].map(frame => [frame,
  process.env.AVATAR_TEST_IMAGE_DIR ? readFileSync(join(process.env.AVATAR_TEST_IMAGE_DIR,frame+'.png')) : image]));
const ready = (id = avatarId, name = '시험 캐릭터') => ({ avatar_id:id,name,status:'ready',progress:3,revision:1,created_at:'2026-12-06T00:00:00Z',updated_at:'2026-12-06T00:00:00Z',error:null,
  frames:Object.fromEntries(['idle','talk_1','talk_2'].map(frame => [frame,{url:'https://untrusted.invalid/'+frame,sha256:'a'.repeat(64),bytes:image.length,width:768,height:768}])) });
type State = { avatars:any[]; selection:any; version:number; account:string; capability:boolean; reads:number; assets:number };
async function fixture(page: Page, state: State, intercept?: (route: Route, path:string) => Promise<boolean>) {
  await page.route('**/api/v1/**', async route => {
    const path=new URL(route.request().url()).pathname.slice('/api/v1/'.length);
    if (intercept && await intercept(route,path)) return;
    let data:unknown=[];
    if(path==='auth') data={authenticated:true};
    if(path==='profile') data={userId:state.account,userName:state.account};
    if(path==='capabilities') data={schemaAvailable:true,avatars:state.capability};
    if(path==='auth/login') {state.account=route.request().postDataJSON().userId; data={};}
    if(path==='avatars') {state.reads++; data={avatars:state.avatars,selection:state.selection,selection_version:state.version,limits:{max_bytes:10485760,max_avatars:5}};}
    if(path.startsWith('avatars/')&&path.includes('/assets/')) {
      state.assets++; const frame=path.split('/').at(-1)!.replace('.png','');
      await route.fulfill({contentType:'image/png',body:previewImages[frame]}); return;
    }
    if(path==='avatars/selection') {
      const body=route.request().postDataJSON(); expect(body.selection_version).toBe(state.version);
      state.selection=body.avatar_id?{avatar_id:body.avatar_id,revision:1}:null; state.version++;
      data={selection:state.selection,selection_version:state.version};
    }
    if(path==='avatars/'+avatarId&&route.request().method()==='DELETE') {
      state.avatars=state.avatars.filter(a=>a.avatar_id!==avatarId);
      if(state.selection?.avatar_id===avatarId) {state.selection=null; state.version++;}
      data={deleted:true,selection:state.selection,selection_version:state.version};
    }
    await route.fulfill({json:{success:true,data}});
  });
  await page.goto('/'); await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  if(state.capability) await page.getByText('캐릭터',{exact:true}).click();
}
const initial = ():State=>({avatars:[],selection:null,version:0,account:'fixture-a',capability:true,reads:0,assets:0});

test('avatar upload progresses to three previews, local talking, one apply, default and deletion', async ({page})=>{
  await page.addInitScript(() => Object.defineProperty(crypto,'randomUUID',{value:undefined,configurable:true}));
  const state=initial(); let uploaded=false, generationPolls=0, applyCalls=0;
  let releaseApply!:()=>void;
  const applyGate=new Promise<void>(resolve=>{releaseApply=resolve;});
  await fixture(page,state,async(route,path)=>{
    const req=route.request();
    if(path==='avatars'&&req.method()==='POST') {
      expect(req.headers()['content-type']).toBe('image/png');
      expect(req.headers()['idempotency-key']).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
      expect(req.postDataBuffer()).toEqual(image);
      expect(new URL(req.url()).searchParams.get('name')).toBe('시험 캐릭터');
      uploaded=true;state.avatars=[{...ready(),status:'generating',progress:1,frames:{}}];
      await route.fulfill({status:202,json:{success:true,data:{avatar:state.avatars[0]}}});return true;
    }
    if(path==='avatars'&&uploaded&&state.avatars.some(a=>a.status==='generating')&&++generationPolls>=2) state.avatars=[ready()];
    if(path==='avatars/selection'&&req.postDataJSON().avatar_id) {applyCalls++;await applyGate;}
    return false;
  });
  await page.getByLabel('캐릭터 사진',{exact:true}).setInputFiles({name:'sample.png',mimeType:'image/png',buffer:image});
  await page.getByLabel('캐릭터 이름',{exact:true}).fill('시험 캐릭터');
  await expect(page.getByText('사진이 OpenAI로 전송되며 생성 비용이 발생합니다.',{exact:true})).toBeVisible();
  await page.getByRole('button',{name:'캐릭터 생성',exact:true}).click();
  const item=page.getByRole('region',{name:'캐릭터 시험 캐릭터'});
  await expect(item).toContainText('1/3 완료');
  await expect(item.locator('.avatar-frames img')).toHaveCount(3,{timeout:10000});
  const loadedAssets=state.assets;
  expect(applyCalls).toBe(0);
  await item.getByRole('button',{name:'말하기 미리보기',exact:true}).click();
  await expect(item.getByText('말하기 미리보기 · 음성 없음',{exact:true})).toBeVisible();
  const stage=item.getByAltText('시험 캐릭터 동작 미리보기');
  const src=await stage.getAttribute('src');
  await expect.poll(()=>stage.getAttribute('src')).not.toBe(src);
  expect(state.assets).toBe(loadedAssets);expect(applyCalls).toBe(0);expect(state.selection).toBeNull();
  await item.getByRole('button',{name:'대기 미리보기',exact:true}).click();
  await expect(stage).toHaveAttribute('src',await item.getByAltText('시험 캐릭터 대기',{exact:true}).getAttribute('src')??'');
  await item.getByRole('button',{name:'로봇에 적용'}).evaluate((button:HTMLButtonElement)=>{button.click();button.click();});
  await expect.poll(()=>applyCalls).toBe(1);releaseApply();
  await expect(item).toContainText('선택됨');
  await expect(item.getByRole('button',{name:'로봇에 적용'})).toBeDisabled();
  await page.getByRole('button',{name:'기본 캐릭터로 복귀'}).click();
  await expect(page.getByText('기본 캐릭터 선택됨',{exact:false})).toBeVisible();
  await item.getByRole('button',{name:'삭제',exact:true}).click();
  await page.getByRole('dialog',{name:'캐릭터 삭제'}).getByRole('button',{name:'삭제',exact:true}).click();
  await expect(page.getByText('등록된 캐릭터가 없습니다.',{exact:true})).toBeVisible();
});

test('invalid photos never upload; a failed retry reuses its key and keeps the selected character', async({page})=>{
  const state=initial();state.avatars=[ready(oldId,'기존 캐릭터')];state.selection={avatar_id:oldId,revision:1};
  const keys:string[]=[];
  await fixture(page,state,async(route,path)=>{
    if(path==='avatars'&&route.request().method()==='POST') {
      keys.push(route.request().headers()['idempotency-key']);
      if(keys.length===1) await route.fulfill({status:502,json:{success:false,message:'서버 연결 실패'}});
      else {
        const avatar={...ready(),status:'error',error:'generation_failed',frames:{},progress:1};state.avatars.push(avatar);
        await route.fulfill({status:202,json:{success:true,data:{avatar}}});
      } return true;
    } return false;
  });
  const input=page.getByLabel('캐릭터 사진',{exact:true});
  await input.setInputFiles({name:'sample.heic',mimeType:'image/heic',buffer:image});
  await expect(page.getByRole('alert')).toContainText('HEIC는 지원하지 않습니다');
  await input.setInputFiles({name:'huge.png',mimeType:'image/png',buffer:Buffer.alloc(10485761)});
  await expect(page.getByRole('alert')).toContainText('10MB 이하');expect(keys).toHaveLength(0);
  await input.setInputFiles({name:'sample.png',mimeType:'image/png',buffer:image});
  await page.getByLabel('캐릭터 이름',{exact:true}).fill('시험 캐릭터');
  await page.getByRole('button',{name:'캐릭터 생성',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('서버 연결 실패');
  await expect(page.getByRole('region',{name:'캐릭터 기존 캐릭터'})).toContainText('선택됨');
  await page.getByRole('button',{name:'캐릭터 생성',exact:true}).click();
  await expect(page.getByRole('region',{name:'캐릭터 시험 캐릭터'})).toContainText('생성 실패');
  expect(keys).toHaveLength(2);expect(keys[0]).toBe(keys[1]);expect(state.selection.avatar_id).toBe(oldId);
});

test('unsupported server has no avatar UI or avatar requests',async({page})=>{
  const state=initial();state.capability=false;await fixture(page,state);
  await expect(page.getByText('캐릭터',{exact:true})).toHaveCount(0);expect(state.reads).toBe(0);
});

test('a partial image read failure releases already downloaded image blobs',async({page})=>{
  await page.addInitScript(()=>{
    const urls={created:[] as string[],revoked:[] as string[]};Object.assign(window,{avatarUrls:urls});
    const create=URL.createObjectURL.bind(URL),revoke=URL.revokeObjectURL.bind(URL);
    URL.createObjectURL=blob=>{const url=create(blob);urls.created.push(url);return url;};
    URL.revokeObjectURL=url=>{urls.revoked.push(url);revoke(url);};
  });
  const state=initial();state.avatars=[ready()];let release!:()=>void;
  const gate=new Promise<void>(resolve=>{release=resolve;});
  await fixture(page,state,async(route,path)=>{
    if(path.endsWith('/assets/talk_2.png')) {await gate;await route.fulfill({status:503,body:''}).catch(()=>{});return true;}
    return false;
  });
  await expect.poll(()=>page.evaluate(()=>(window as any).avatarUrls.created.length)).toBeGreaterThan(0);
  release();await expect(page.getByText('캐릭터 이미지 연결 실패',{exact:true})).toBeVisible();
  await expect.poll(()=>page.evaluate(()=>{const u=(window as any).avatarUrls;return u.created.every((s:string)=>u.revoked.includes(s));})).toBe(true);
});

test('account switch aborts an old list read and discards late results',async({page})=>{
  const state=initial();let held=false,release!:()=>void;
  const gate=new Promise<void>(resolve=>{release=resolve;});
  await fixture(page,state,async(route,path)=>{
    if(path==='avatars'&&state.account==='fixture-a') {
      held=true;await gate;
      await route.fulfill({json:{success:true,data:{avatars:[ready(avatarId,'이전 계정 사진')],selection:null,selection_version:0,limits:{max_bytes:10485760,max_avatars:5}}}}).catch(()=>{});
      return true;
    }return false;
  });
  await expect.poll(()=>held).toBe(true);
  await page.getByRole('button',{name:'설정',exact:true}).click();
  await page.getByRole('button',{name:'계정 변경',exact:true}).click();
  await page.getByLabel('변경할 사용자 ID').fill('fixture-b');await page.getByLabel('변경할 API 키').fill('fixture-b-key');
  await page.getByRole('button',{name:'이 계정 적용',exact:true}).click();
  await expect(page.getByRole('heading',{name:'fixture-b',exact:true})).toBeVisible();
  release();
  await page.getByRole('button',{name:'로봇 관리',exact:true}).click();
  await page.getByText('캐릭터',{exact:true}).click();
  await expect(page.getByText('등록된 캐릭터가 없습니다.',{exact:true})).toBeVisible();
  await expect(page.getByText('이전 계정 사진',{exact:true})).toHaveCount(0);
});

test('failed apply preserves previous selection and refetches the version',async({page})=>{
  const state=initial();state.avatars=[ready(oldId,'기존 캐릭터'),ready()];state.selection={avatar_id:oldId,revision:1};let attempts=0;
  await fixture(page,state,async(route,path)=>{
    if(path==='avatars/selection'&&++attempts===1) {
      state.version=7;await route.fulfill({status:409,json:{success:false,message:'선택이 변경되었습니다. 다시 확인하세요.'}});return true;
    }return false;
  });
  const item=page.getByRole('region',{name:'캐릭터 시험 캐릭터'});
  await item.getByRole('button',{name:'로봇에 적용'}).click();
  await expect(page.getByRole('alert')).toContainText('선택이 변경');
  await expect(page.getByRole('region',{name:'캐릭터 기존 캐릭터'})).toContainText('선택됨');
  expect(state.selection.avatar_id).toBe(oldId);
  await item.getByRole('button',{name:'로봇에 적용'}).click();
  await expect(item).toContainText('선택됨');expect(state.version).toBe(8);
});

for(const width of [320,390]) test('avatar settings fit '+width+'px and deletion stays visible',async({page},testInfo)=>{
  await page.setViewportSize({width,height:844});
  const state=initial();state.avatars=[ready()];state.selection={avatar_id:avatarId,revision:1};await fixture(page,state);
  const item=page.getByRole('region',{name:'캐릭터 시험 캐릭터'});
  await expect(item.locator('.avatar-frames img')).toHaveCount(3);
  await item.getByRole('button',{name:'말하기 미리보기'}).click();
  await expect(item.getByAltText('시험 캐릭터 동작 미리보기')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({path:testInfo.outputPath('avatar-'+width+'.png'),fullPage:true});
  await item.getByRole('button',{name:'삭제',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'캐릭터 삭제'});
  await expect(dialog).toContainText('기본 캐릭터로 돌아갑니다');
  const bounds=await dialog.boundingBox();expect(bounds?.x).toBeGreaterThanOrEqual(0);expect((bounds?.x??0)+(bounds?.width??0)).toBeLessThanOrEqual(width);
  await expect(dialog.getByRole('button',{name:'삭제',exact:true})).toBeVisible();
});
