import React, {useEffect, useState} from 'react';
import {voiceState,voiceBusy} from './ConversationVoice';
import ResponseLanguage from './ResponseLanguage';

const MODELS={realtime:'gpt-realtime-2.1',live:'gpt-live-1.1'};

export function conversationState(s) {
  const known=s.conversation_schema===2&&Object.hasOwn(MODELS,s.conversation_mode)
    &&s.conversation_model===MODELS[s.conversation_mode]
    &&(s.conversation_mode!=='live'||s.diagnostic===true)&&voiceState(s).known;
  return {known,live:known&&s.conversation_mode==='live'};
}

export default function ConversationMode({s,send,disabled,commandError,pending,setPending}) {
  const {known,live}=conversationState(s);
  const [timedOut,setTimedOut]=useState(false);
  const supported=s.diagnostic===true;
  const locked=disabled||!known||voiceBusy(s)||pending!==null;

  useEffect(()=>{
    if(pending!==null&&(!supported||disabled||!known||commandError||s.conversation_mode===pending))setPending(null);
  },[supported,disabled,known,commandError,s.conversation_mode,pending,setPending]);
  useEffect(()=>{
    if(pending===null)return;
    const timer=setTimeout(()=>setTimedOut(true),8000);
    return()=>clearTimeout(timer);
  },[pending]);
  useEffect(()=>{setTimedOut(false);},[s.conversation_mode,disabled]);

  const language=<ResponseLanguage state={s.response_language} disabled={disabled} live={live}/>;
  if(!supported)return language;
  return <><div data-testid="conversation-mode-settings">
    <label>대화 모델<select aria-label="대화 모델" value={known?s.conversation_mode:''} disabled={locked}
      onChange={e=>{setTimedOut(false);setPending(e.target.value);send({type:'conversation_mode',mode:e.target.value});}}>
      {!known&&<option value="">선택 확인 필요</option>}
      <option value="realtime">Realtime 2.1</option><option value="live">Live 1.1</option>
    </select></label>
    {!known?<p className="subtle" role="status">대화 모델 상태 확인 필요 · 앱 업데이트 후 다시 연결</p>
      :pending!==null?<p className="subtle" role="status">대화 모델 변경 확인 중</p>:null}
    {live&&<p className="subtle">이어폰 사용 권장</p>}
    {timedOut&&pending!==null&&<p className="subtle" role="alert">선택 확인 지연 · 연결 상태 확인 필요</p>}
  </div>{language}</>;
}
