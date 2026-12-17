import React, {useEffect} from 'react';
import PromptVoice from './PromptVoice';

const TTS_MODELS=['cosyvoice','qwen-0.6b','qwen-1.7b'];
const object=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
const voiceList=value=>Array.isArray(value)&&value.length>0&&value.every(id=>typeof id==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(id))
  &&new Set(value).size===value.length;
const selectedVoice=value=>value===null||(object(value)&&typeof value.voice_id==='string'&&/^[0-9a-f]{32}$/.test(value.voice_id)
  &&Number.isSafeInteger(value.revision)&&value.revision>0&&['qwen-0.6b','qwen-1.7b'].includes(value.tts_model));
export const voiceTitle=value=>typeof value==='string'?value.charAt(0).toUpperCase()+value.slice(1):'';
export const voiceBusy=s=>s.active||s.stopping||s.checking||s.voice_library_busy||s.prompt_voice_busy
  ||s.manual_start_pending||['connecting','closing','saving'].includes(s.mode);

export function voiceState(s,mode=s.conversation_mode) {
  const lists={realtime:s.realtime_builtin_voices,live:s.live_builtin_voices};
  const rows=s.conversation_voices;
  const rowValid=(key,row)=>object(row)&&['builtin','cloned_tts',...(key==='live'?['prompt']:[])].includes(row.kind)
    &&lists[key].includes(row.builtin_voice)&&TTS_MODELS.includes(row.tts_model)&&selectedVoice(row.selection)
    &&(!row.selection||row.selection.tts_model===row.tts_model)
    &&(key!=='live'||row.prompt_voice_id===null||(typeof row.prompt_voice_id==='string'&&/^voice_[A-Za-z0-9_-]{1,240}$/.test(row.prompt_voice_id)))
    &&(key!=='realtime'||row.prompt_voice_id==null);
  const known=s.conversation_voice_schema===1&&object(rows)&&voiceList(lists.realtime)&&lists.realtime.length===10
    &&voiceList(lists.live)&&lists.live.includes('noeul')&&lists.live.includes('marin')
    &&rowValid('realtime',rows.realtime)&&rowValid('live',rows.live)&&['realtime','live'].includes(mode)
    &&typeof s.prompt_voice_busy==='boolean'&&['','load','save'].includes(s.conversation_voice_error);
  const profile=known?rows[mode]:null;
  return {known,profile,builtins:known?lists[mode]:[],cloned:profile?.kind==='cloned_tts',
    ready:known&&(profile.kind!=='prompt'||profile.prompt_voice_id!==null)};
}

export function voiceLabel(s) {
  const {known,profile}=voiceState(s);
  if(!known)return '음성 선택 확인 필요';
  if(profile.kind==='cloned_tts')return '개인 음성';
  if(profile.kind==='prompt')return '설명으로 만든 음성';
  return `${s.conversation_mode==='live'?'Live 자체 음성':'Realtime 음성'} · ${voiceTitle(profile.builtin_voice)}`;
}

export default function ConversationVoice({s,send,disabled,busy=false,commandError,pending,setPending,onPromptBusy,onPromptReady}) {
  const voice=voiceState(s),{profile,builtins}=voice;
  const mode=s.conversation_mode;
  const known=voice.known&&s.conversation_schema===2
    &&s.conversation_model===(mode==='live'?'gpt-live-1.1':'gpt-realtime-2.1');
  const locked=disabled||busy||!known||voiceBusy(s)||pending!==null;
  useEffect(()=>{
    if(pending!==null&&(!known||disabled||commandError||s.conversation_voice_error==='save'||pending.mode!==mode
      ||Object.entries(pending.patch).every(([key,value])=>profile?.[key]===value)))setPending(null);
  },[known,disabled,commandError,s.conversation_voice_error,mode,profile,pending,setPending]);
  const choose=(message,patch)=>{setPending({mode,patch});send(message);};
  if(s.diagnostic!==true)return null;
  return <div data-testid="conversation-voice-settings">
    <label>음성 종류<select aria-label="음성 종류" value={known?profile.kind:''} disabled={locked}
      onChange={e=>choose({type:'conversation_voice',mode,kind:e.target.value},{kind:e.target.value})}>
      {!known&&<option value="">선택 확인 필요</option>}
      <option value="builtin">기본 음성</option>
      {mode==='live'&&<option value="prompt">설명으로 만든 음성</option>}
      <option value="cloned_tts">개인 음성</option>
    </select></label>
    {!known&&<p className="subtle" role="status">음성 선택 상태 확인 필요 · 앱 업데이트 후 다시 연결</p>}
    {known&&profile.kind==='builtin'&&<label>기본 음성<select aria-label="기본 음성" value={profile.builtin_voice} disabled={locked}
      onChange={e=>choose({type:'builtin_voice',mode,voice:e.target.value},{builtin_voice:e.target.value})}>
      {builtins.map(id=><option key={id} value={id}>{voiceTitle(id)}</option>)}
    </select></label>}
    {known&&mode==='live'&&profile.kind==='cloned_tts'&&<p className="subtle">문장별 합성 · 재생 중 마이크 입력 일시 차단</p>}
    {pending!==null&&<p className="subtle" role="status">음성 선택 변경 확인 중</p>}
    {s.conversation_voice_error&&<p className="subtle" role="alert">{s.conversation_voice_error==='save'
      ?'음성 선택 저장 실패 · 이전 선택 유지':'저장된 음성 선택 확인 필요 · 다시 선택해 저장'}</p>}
    {known&&mode==='live'&&profile.kind==='prompt'&&<PromptVoice selected={profile.prompt_voice_id} available={s.prompt_voice_library_available===true}
      disabled={disabled||!!s.active||!!s.stopping||!!s.checking||!!s.voice_library_busy||!!s.manual_start_pending
        ||['connecting','closing','saving'].includes(s.mode)||pending!==null}
      onBusyChange={onPromptBusy} onReadyChange={onPromptReady}
      onSelect={voice_id=>choose({type:'prompt_voice',voice_id},{prompt_voice_id:voice_id})}/>}
  </div>;
}
