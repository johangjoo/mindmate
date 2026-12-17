import React, {useEffect, useRef, useState} from 'react';
import './response-language.css';

const languages={auto:'자동',ko:'한국어',ja:'일본어',en:'영어',zh:'중국어'};
const valid=code=>typeof code==='string'&&Object.hasOwn(languages,code);

export default function ResponseLanguage({state,disabled,live}) {
  const [draft,setDraft]=useState(null);
  const [request,setRequest]=useState(null);
  const controller=useRef(null);
  const {version,language,current,desired,pending,saving,error}=state||{};
  const known=valid(language)&&Number.isSafeInteger(version)&&version>=0;
  const available=known&&state.available===true&&typeof saving==='boolean'&&error!=='unavailable';
  // A draft belongs to the version the user actually saw. Never rebase it on a newer setting.
  const stale=draft!==null&&(draft.version!==version||draft.previous!==language);
  const changed=request&&known&&version>request.version;
  const sending=request?.status==='sending';
  const waiting=request?.status==='waiting'&&!changed;
  const locked=disabled||!available||saving||sending||waiting;
  const selected=available&&!stale&&draft?draft.language:known?language:'ko';
  const reapply=available&&!draft&&!live&&!pending&&valid(current)&&current!==language;
  const canSave=!locked&&!stale&&(!!draft||reapply);

  useEffect(()=>()=>controller.current?.abort(),[]);
  useEffect(()=>{
    if(changed&&request.status==='waiting'){
      setDraft(null);
      setRequest(previous=>({...previous,status:previous.language===language?'saved':'conflict'}));
    }
  },[changed,request,language]);
  useEffect(()=>{
    if(!waiting)return;
    const timer=setTimeout(()=>{
      setDraft(null);
      setRequest(previous=>({...previous,status:'failed'}));
    },8000);
    return()=>clearTimeout(timer);
  },[waiting]);

  async function save() {
    if(!canSave||controller.current)return;
    const attempt={language:selected,version};
    const abort=new AbortController();
    controller.current=abort;
    const timer=setTimeout(()=>abort.abort(),12000);
    setRequest({...attempt,status:'sending'});
    try{
      const result=await fetch('/api/response-language',{method:'POST',signal:abort.signal,
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({response_language:attempt.language,expected_version:attempt.version})});
      if(!result.ok){
        setRequest({...attempt,status:result.status===409?'conflict':'failed'});
        setDraft(null);
        return;
      }
      // The shared state is authoritative even if another device updated it during the POST.
      setRequest({...attempt,status:'waiting'});
    }catch{
      setDraft(null);
      setRequest({...attempt,status:'failed'});
    }finally{
      clearTimeout(timer);
      controller.current=null;
    }
  }

  let notice='';
  if(!available)notice='계정의 답변 언어를 읽을 수 없습니다.';
  else if(sending||saving||waiting)notice='저장 확인 중…';
  else if(request?.status==='conflict'||(!draft&&!request&&error==='conflict')||
    (stale&&(!changed||request.language!==language))){
    notice='계정 설정이 변경됐습니다. 현재 언어를 확인한 뒤 다시 선택하세요.';
  }else if(!changed&&(request?.status==='failed'||(!draft&&!request&&error==='failed'))){
    notice='저장을 확인할 수 없습니다. 언어를 다시 선택하세요.';
  }else if(changed&&request.status==='saved'&&request.language===language)notice='저장됨';

  return <div className="response-language">
    <label htmlFor="response-language">답변 언어</label>
    <div className="language-controls">
      <select id="response-language" aria-describedby="language-status" disabled={locked} value={selected}
        onChange={e=>{
          setRequest(null);
          setDraft(e.target.value===language?null:{language:e.target.value,previous:language,version});
        }}>
        {Object.entries(languages).map(([code,label])=><option key={code} value={code}>{label}</option>)}
      </select>
      <button type="button" aria-label={reapply?'답변 언어 다시 저장':'답변 언어 저장'}
        disabled={!canSave} onClick={save}>{reapply?'다시 저장':'저장'}</button>
    </div>
    <div id="language-status" role="status" aria-atomic="true">
      {notice&&<p>{notice}</p>}
      {pending===true?<p>다음 답변부터 {valid(desired)?languages[desired]:'적용'}</p>
        :valid(current)&&current!==language&&<p>현재 대화 · {languages[current]}
          {live&&available&&<> · 다음 대화부터 {languages[language]}</>}</p>}
    </div>
  </div>;
}
