import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const row=(turn,seconds,model='qwen-0.6b',mode='cosyvoice_tts')=>({turn,seconds,model,mode,status:'measured'});
async function fixture(page) {
  // Supply the current per-conversation voice contract used by the real backend.
  let s=withVoices({type:'state',diagnostic:true,config_ready:true,active:true,mode:'thinking',
    camera_source:'simulated',camera_status:'off',camera_test_mode:'scene',camera_mode:'hand',
    output:'cosyvoice_tts',tts_model:'qwen-1.7b',tts_model_choices:['cosyvoice','qwen-0.6b','qwen-1.7b'],
    response_latency:{current:null,recent:[]},metrics:{first_audio_queue_ms:18},logs:[],transcripts:[],devices:[],session_elapsed_s:10});
  let socket;
  const commands=[];
  await page.routeWebSocket('**/ws',ws=>{socket=ws;ws.send(JSON.stringify(s));ws.onMessage(raw=>commands.push(JSON.parse(raw)));});
  await page.goto('/');
  await expect(page.getByText('프로그램 연결됨')).toBeVisible();
  return {commands,update(value){s={...s,response_latency:value};socket.send(JSON.stringify(s));},
    disconnect(){socket.close();}};
}

test('per-turn callback result is distinct from queue time and next model selection',async({page})=>{
  const f=await fixture(page), panel=page.getByTestId('response-latency');
  const selectedModel=page.getByRole('combobox',{name:'음성 모델',exact:true});
  await expect(selectedModel).toHaveValue('qwen-1.7b');
  await expect(panel.getByRole('status')).toHaveText('미측정');
  f.update({current:{...row(1,null,'cosyvoice'),status:'waiting',waiting_s:1.3},recent:[]});
  await expect(panel.getByRole('status')).toContainText('출력 대기 · 1.3초');
  await expect(panel).not.toContainText('0.00초');
  f.update({current:row(1,2.45,'cosyvoice'),recent:[row(1,2.45,'cosyvoice')]});
  await expect(panel.getByRole('status')).toContainText('2.45초');
  await expect(panel.getByRole('status')).toContainText('CosyVoice');
  await expect(panel.getByRole('status')).not.toContainText('Qwen 1.7B');
  await expect(selectedModel).toHaveValue('qwen-1.7b');
  await expect(panel).toContainText('VAD 감지·이벤트 수신 전 지연');
  expect(f.commands).toEqual([]);
});

test('STOP, errors, silent output, missing boundary and session reset never fabricate zero',async({page})=>{
  const f=await fixture(page), panel=page.getByTestId('response-latency');
  for(const [status,text] of [['cancelled','중단'],['error','오류'],['no_audio','유효 음성 없음'],
    ['ended','대화 종료'],['speaking','발화 중'],['unavailable','종료 기준 없음']]){
    f.update({current:{...row(2,null),status},recent:[row(1,3.01)]});
    await expect(panel.getByRole('status')).toContainText(text);
    await expect(panel.getByRole('status')).not.toContainText('0.00초');
  }
  f.update({current:null,recent:[]});
  await expect(panel.getByRole('status')).toHaveText('미측정');
  await expect(panel.locator('details')).toHaveCount(0);
  f.disconnect();
  await expect(panel.getByRole('status')).toContainText('연결 끊김');
});

test('recent modes/models fit desktop and narrow layouts',async({page})=>{
  const f=await fixture(page), panel=page.getByTestId('response-latency');
  const recent=[row(6,1.23,'gpt-realtime-2','realtime_audio'),row(5,12.4,'qwen-1.7b'),
    row(4,4.56),row(3,2.22,'cosyvoice'),row(2,3),row(1,1)];
  f.update({current:recent[0],recent});
  await panel.locator('summary').click();
  await expect(panel.locator('li')).toHaveCount(5);
  await expect(panel.getByRole('status')).toContainText('Realtime 직접 · gpt-realtime-2');
  await expect(panel).toContainText('Qwen 1.7B Base');
  for(const width of [1280,390,320]){
    await page.setViewportSize({width,height:1000});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    const box=await panel.boundingBox();
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x+box.width).toBeLessThanOrEqual(width);
    await panel.screenshot({path:`test-results/response-latency-${width}.png`});
  }
  expect(f.commands).toEqual([]);
});
