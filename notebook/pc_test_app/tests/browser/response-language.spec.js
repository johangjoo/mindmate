import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const preference={language:'ko',version:2,current:null,pending:false,available:true,saving:false,error:''};
const select=page=>page.getByRole('combobox',{name:'답변 언어',exact:true});
const save=page=>page.getByRole('button',{name:/^답변 언어 (다시 )?저장$/});
const status=page=>page.locator('#language-status');

async function fixture(page) {
  let state=withVoices({type:'state',diagnostic:true,active:false,mode:'idle',config_ready:true,
    output:'realtime_audio',metrics:{},logs:[],transcripts:[],devices:[],camera_source:'simulated',
    session_elapsed_s:5,live_voice:'noeul',response_language:preference});
  let socket,timer,code=200;
  const posts=[],commands=[],errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/**',route=>{
    const request=route.request();
    if(new URL(request.url()).pathname!=='/api/response-language'||request.method()!=='POST'){
      errors.push('Unexpected request');return route.abort();
    }
    const body=request.postDataJSON();
    posts.push(body);
    return route.fulfill({status:code,json:code===200?{...preference,version:body.expected_version+1,
      language:body.response_language}:{error:'test'}});
  });
  const publish=()=>socket.send(JSON.stringify(state));
  await page.routeWebSocket('**/ws',ws=>{
    socket=ws;publish();
    timer=setInterval(publish,450);
    ws.onMessage(raw=>commands.push(raw));
    ws.onClose(()=>clearInterval(timer));
  });
  page.once('close',()=>clearInterval(timer));
  await page.goto('/');
  await expect(select(page)).toBeEnabled();
  return {posts,reply(status){code=status;},
    update(value,patch={}){state={...state,...patch,response_language:value};publish();},
    check(){expect(errors).toEqual([]);expect(commands).toEqual([]);}};
}

test('language saves explicitly, waits for updated account version and follows later changes',async({page})=>{
  const f=await fixture(page);
  await expect(select(page).locator('option')).toHaveText(['자동','한국어','일본어','영어','중국어']);
  await expect(select(page)).toHaveValue('ko');
  await expect(save(page)).toBeDisabled();
  await select(page).selectOption('ja');
  f.update(preference);
  await expect(select(page)).toHaveValue('ja');
  expect(f.posts).toEqual([]);
  await save(page).click();
  await expect.poll(()=>f.posts).toEqual([{response_language:'ja',expected_version:2}]);
  await expect(select(page)).toBeDisabled();
  await expect(status(page)).toContainText('저장 확인 중');
  f.update({...preference,language:'ja',version:3});
  await expect(status(page)).toHaveText('저장됨');
  await expect(save(page)).toBeDisabled();
  f.update({...preference,language:'auto',version:4});
  await expect(select(page)).toHaveValue('auto');
  await expect(status(page)).toBeEmpty();
  await select(page).selectOption('zh');
  f.update({...preference,language:'auto',version:5});
  await expect(select(page)).toHaveValue('auto');
  await expect(save(page)).toBeDisabled();
  await expect(status(page)).toContainText('다시 선택');
  expect(f.posts).toHaveLength(1);
  f.check();
});

test('409 and network failures never resubmit or falsely report success',async({page})=>{
  const f=await fixture(page);
  f.reply(409);
  await select(page).selectOption('en');
  await save(page).click();
  await expect(status(page)).toContainText('계정 설정이 변경');
  f.update({...preference,language:'zh',version:3,error:'conflict'});
  await expect(select(page)).toHaveValue('zh');
  await expect(save(page)).toBeDisabled();
  f.reply(502);
  await select(page).selectOption('auto');
  await save(page).click();
  await expect(status(page)).toContainText('저장을 확인할 수 없습니다');
  await expect(select(page)).toHaveValue('zh');
  await expect(save(page)).toBeDisabled();
  expect(f.posts).toEqual([{response_language:'en',expected_version:2},{response_language:'auto',expected_version:3}]);
  f.check();
});

test('old or invalid server and concurrent writes cannot change the account',async({page})=>{
  const f=await fixture(page);
  for(const value of [undefined,{...preference,available:false},{...preference,language:'xx'},
    {...preference,version:true},{...preference,version:-1},{...preference,error:'unavailable'}]){
    f.update(value);
    await expect(select(page)).toBeDisabled();
    await expect(select(page)).toHaveValue('ko');
    await expect(status(page)).toContainText('읽을 수 없습니다');
    await expect(save(page)).toBeDisabled();
  }
  f.update({...preference,saving:true});
  await expect(status(page)).toContainText('저장 확인 중');
  await expect(select(page)).toBeDisabled();
  f.update(preference);
  await expect(select(page)).toBeEnabled();
  expect(f.posts).toEqual([]);
  f.check();
});

test('a session override never labels the account default as the next response language',async({page})=>{
  const f=await fixture(page);
  f.update({...preference,current:'ko',pending:true,desired:'ja'},{active:true,mode:'speaking'});
  await expect(status(page)).toHaveText('다음 답변부터 일본어');
  await expect(select(page)).toHaveValue('ko');
  await expect(save(page)).toBeDisabled();
  f.update({...preference,current:'ja',desired:'ja'});
  await expect(status(page)).toHaveText('현재 대화 · 일본어');
  await expect(save(page)).toHaveText('다시 저장');
  await save(page).click();
  await expect.poll(()=>f.posts).toEqual([{response_language:'ko',expected_version:2}]);
  f.update({...preference,version:3,current:'ko',desired:'ko'});
  await expect(status(page)).toHaveText('저장됨');
  await expect(save(page)).toBeDisabled();
  f.check();
});

test('current conversation, next answer and next Live session remain distinct at three widths',async({page})=>{
  const f=await fixture(page);
  const speaking={active:true,mode:'speaking'};
  f.update({...preference,current:'en'},speaking);
  await expect(status(page)).toHaveText('현재 대화 · 영어');
  await expect(select(page)).toBeEnabled();
  await select(page).selectOption('zh');
  await save(page).click();
  await expect.poll(()=>f.posts.length).toBe(1);
  f.update({...preference,current:'en',language:'zh',desired:'zh',version:3,pending:true});
  await expect(status(page)).toContainText('다음 답변부터 중국어');
  f.update({...preference,current:'zh',language:'zh',version:3});
  await expect(status(page)).not.toContainText('다음 답변');
  f.update({...preference,current:'zh',language:'ja',version:4},
    {conversation_mode:'live',conversation_model:'gpt-live-1.1'});
  await expect(status(page)).toHaveText('현재 대화 · 중국어 · 다음 대화부터 일본어');
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:850});
    await select(page).scrollIntoViewIfNeeded();
    const bounds=await page.locator('.response-language').evaluate(el=>{
      const s=el.querySelector('select').getBoundingClientRect(),b=el.querySelector('button').getBoundingClientRect();
      return el.clientWidth>=el.scrollWidth&&s.left>=0&&s.right<=b.left&&b.right<=window.innerWidth&&s.width>80;
    });
    expect(bounds).toBe(true);
  }
  expect(f.posts).toEqual([{response_language:'zh',expected_version:2}]);
  f.check();
});
