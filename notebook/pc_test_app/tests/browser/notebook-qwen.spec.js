import {test,expect} from '@playwright/test';
import {withVoices} from './voice-state';

const model='qwen-1.7b';
const row={voice_id:'a'.repeat(32),name:'시험',revision:3,status:'ready',transcript:'시험',duration_s:5};

for(const mode of ['realtime','live']){
  test(mode+' keeps native voices selectable with Qwen 1.7B for external output',async({page})=>{
    const state=withVoices({type:'state',diagnostic:true,config_ready:true,mode:'idle',active:false,
      conversation_mode:mode,conversation_model:mode==='live'?'gpt-live-1.1':'gpt-realtime-2.1',
      output:'cosyvoice_tts',live_voice:'noeul',tts_model:model,tts_model_choices:[model],
      voice_library_available:true,voice_library_status:'ready',custom_voice_selection:null,
      camera_source:'simulated',camera_status:'off',camera_mode:'scene',metrics:{},logs:[],transcripts:[],devices:[]});
    const profile=state.conversation_voices[mode];
    profile.kind='cloned_tts';
    await page.routeWebSocket('**/ws',ws=>{
      const push=()=>ws.send(JSON.stringify(state));
      ws.onMessage(raw=>{
        const command=JSON.parse(raw);
        if(command.type==='conversation_voice'){
          profile.kind=command.kind;
          state.output='realtime_audio';
          push();
        }
      });
      push();
      const heartbeat=setInterval(push,500);
      ws.onClose(()=>clearInterval(heartbeat));
    });
    await page.route('**/api/voices**',route=>route.fulfill({json:{voices:[row],selection:null,
      limits:{max_voices:5},supported_models:['qwen-0.6b',model]}}));
    await page.goto('/');
    await page.getByText('목소리 등록',{exact:true}).click();
    for(const label of ['음성 모델','시험 재생 모델']){
      const select=page.getByLabel(label,{exact:true});
      await expect(select).toBeVisible();
      await expect(select).toBeDisabled();
      await expect(select).toHaveValue(model);
      await expect(select.locator('option')).toHaveText(['Qwen3-TTS 1.7B']);
    }
    const kind=page.getByLabel('음성 종류',{exact:true});
    await expect(kind.locator('option[value="prompt"]')).toHaveCount(mode==='live'?1:0);
    await kind.selectOption('builtin');
    const builtin=page.getByLabel('기본 음성',{exact:true});
    await expect(builtin).toBeEnabled();
    await expect(builtin).toHaveValue(mode==='live'?'noeul':'marin');
  });
}
