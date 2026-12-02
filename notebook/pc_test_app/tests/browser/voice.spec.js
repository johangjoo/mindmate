import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const models=['cosyvoice','qwen-0.6b','qwen-1.7b'];

test('idle voice choices persist while active conversation locks them and Realtime STOP keeps listening',async({page})=>{
  const f=await fixture(page);
  const model=page.getByRole('combobox',{name:'음성 모델',exact:true});
  for(const id of models) {
    await expect(model).toBeEnabled();await model.selectOption(id);f.update({tts_model:id});
    await expect(model).toHaveValue(id);
  }
  await page.getByRole('button',{name:'대화 시작',exact:true}).click();
  f.update({active:true,mode:'speaking'});
  await expect(model).toBeDisabled();
  await expect(page.getByRole('heading',{name:'응답 재생 중',exact:true})).toBeVisible();
  await expect(page.getByRole('combobox',{name:'캐릭터',exact:true})).toHaveCount(0);
  await page.reload();await expect(model).toHaveValue('qwen-1.7b');await expect(model).toBeDisabled();
  await page.getByRole('button',{name:/손바닥 STOP/}).click();f.update({mode:'listening'});
  await expect(page.getByRole('heading',{name:'듣는 중',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'대화 종료',exact:true}).click();f.update({active:false,mode:'idle'});
  await expect(page.getByRole('button',{name:'대화 시작',exact:true})).toBeEnabled();
  await page.getByRole('combobox',{name:'음성 종류',exact:true}).selectOption('builtin');f.update({output:'realtime_audio'});
  await expect(model).toBeDisabled();
  await expect(model).toHaveValue('qwen-1.7b');
  await page.getByRole('combobox',{name:'음성 종류',exact:true}).selectOption('cloned_tts');f.update({output:'cosyvoice_tts'});
  await expect(model).toBeEnabled();
  expect(f.commands.filter(command=>command.type==='stop')).toHaveLength(1);
});

async function fixture(page) {
  let s={type:'state',diagnostic:true,config_ready:true,active:false,mode:'idle',
    conversation_schema:2,conversation_mode:'realtime',conversation_model:'gpt-realtime-2.1',live_voice:'noeul',
    camera_source:'simulated',camera_status:'off',camera_test_mode:'scene',camera_mode:'hand',
    output:'cosyvoice_tts',tts_model:'qwen-0.6b',tts_model_choices:models,
    metrics:{},logs:[],transcripts:[{id:1,role:'assistant',text:'원래 답변 그대로'}],devices:[],session_elapsed_s:10};
  let socket,heartbeat;
  const commands=[];
  await page.routeWebSocket('**/ws',ws=>{
    clearInterval(heartbeat);socket=ws;ws.send(JSON.stringify(withVoices(s)));
    const timer=setInterval(()=>ws.send(JSON.stringify(withVoices(s))),400);heartbeat=timer;ws.onClose(()=>clearInterval(timer));
    ws.onMessage(raw=>commands.push(JSON.parse(raw)));
  });
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  page.once('close',()=>clearInterval(heartbeat));
  return {commands,update(change){s={...s,...change};socket.send(JSON.stringify(withVoices(s)));},
    disconnect(){socket.close();}};
}

test('model selection is acknowledged by server and save/load errors do not fabricate a selection',async({page})=>{
  const f=await fixture(page);
  const panel=page.getByTestId('voice-model-settings');
  const errors=page.getByTestId('conversation-voice-settings');
  const model=page.getByRole('combobox',{name:'음성 모델',exact:true});
  await model.selectOption('qwen-1.7b');
  expect(f.commands).toEqual([{type:'tts_model',model:'qwen-1.7b'}]);
  f.update({tts_model:'qwen-0.6b',tts_settings_error:'save'});
  await expect(model).toHaveValue('qwen-0.6b');
  await expect(errors.getByRole('alert')).toContainText('이전 선택 유지');
  await expect(page.locator('.turn.assistant p')).toHaveText('원래 답변 그대로');
  f.update({tts_model:'cosyvoice',tts_settings_error:'load'});
  await expect(errors.getByRole('alert')).toContainText('다시 선택해 저장');
  f.update({tts_settings_error:'',tts_model_choices:undefined});
  await expect(model).toBeDisabled();
  await expect(panel).toContainText('업데이트 대기');
  f.update({tts_model_choices:models});
  f.disconnect();
  await expect(model).toBeDisabled();
});

test('voice model settings fit desktop and narrow screens',async({page})=>{
  await fixture(page);
  const panel=page.getByTestId('voice-model-settings');
  for(const width of [1280,390,320]) {
    await page.setViewportSize({width,height:900});
    await expect(panel).toContainText('모델별 음성 선택 저장');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    const box=await panel.boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x+box.width).toBeLessThanOrEqual(width);
    await panel.screenshot({path:`test-results/voice-model-${width}.png`});
  }
});
