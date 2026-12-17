import React, {useCallback, useEffect, useRef, useState} from 'react';

const statuses={creating:'생성 중',ready:'저장됨',failed:'생성 실패',outcome_unknown:'생성 결과 확인 필요',
  deleting:'삭제 중',delete_failed:'삭제 실패',delete_unknown:'삭제 결과 확인 필요',deleted:'삭제됨'};
const pendingStatus=status=>['creating','deleting'].includes(status);
const unknownStatus=status=>['outcome_unknown','delete_unknown'].includes(status);
const requestId=value=>typeof value==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
const voiceId=value=>typeof value==='string'&&/^voice_[A-Za-z0-9_-]{1,240}$/.test(value);
const unicodeText=(value,max)=>typeof value==='string'&&Array.from(value).length>0&&Array.from(value).length<=max
  &&Array.from(value).every(char=>{const point=char.codePointAt(0);return point<0xd800||point>0xdfff;});
const record=value=>value&&typeof value==='object'&&!Array.isArray(value)&&requestId(value.request_id)
  &&(value.voice_id===null||voiceId(value.voice_id))&&unicodeText(value.name,256)
  &&unicodeText(value.prompt,2000)&&Object.hasOwn(statuses,value.status)
  &&(value.status!=='ready'||voiceId(value.voice_id));
const sameDraft=(a,b)=>a?.name===b.name&&a?.prompt===b.prompt;

async function api(suffix='',{method='GET',body,signal}={}) {
  const controller=new AbortController(),abort=()=>controller.abort();
  if(signal?.aborted)controller.abort();else signal?.addEventListener('abort',abort,{once:true});
  const timer=setTimeout(abort,10000);
  try{
    const response=await fetch('/api/live/voices'+suffix,{method,signal:controller.signal,
      headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
    if(!response.ok){
      const text=await response.text();let detail;
      if(text.length<=1048576){try{detail=JSON.parse(text);}catch{}}
      throw Object.assign(new Error('prompt_voice_request_failed'),{status:response.status,
        creation_outcome:detail?.creation_outcome,request_id:detail?.request_id});
    }
    const text=await response.text();
    if(text.length>1048576)throw new Error('prompt_voice_response_too_large');
    return JSON.parse(text);
  }finally{clearTimeout(timer);signal?.removeEventListener('abort',abort);}
}

export default function PromptVoice({selected,disabled,available,onSelect,onBusyChange,onReadyChange}) {
  const [rows,setRows]=useState([]),[verified,setVerified]=useState(false),[loading,setLoading]=useState(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [name,setName]=useState(''),[prompt,setPrompt]=useState(''),[unconfirmed,setUnconfirmed]=useState(null);
  const [confirmDelete,setConfirmDelete]=useState(null),[pollPaused,setPollPaused]=useState(false);
  const [pollTick,setPollTick]=useState(0);
  const [limits,setLimits]=useState({max_voices:5,max_pending_per_user:1});
  const mounted=useRef(true),operation=useRef(false),epoch=useRef(0),pollCount=useRef(0),pollFailures=useRef(0);
  const latest=useRef({});latest.current={rows,unconfirmed};
  const pending=rows.some(row=>pendingStatus(row.status));
  const localBusy=busy||loading||pending;
  const selectedReady=verified&&rows.some(row=>row.voice_id===selected&&row.status==='ready');
  const locked=disabled||!available||busy||loading;
  const unknown=!!unconfirmed||rows.some(row=>unknownStatus(row.status));
  const createLocked=locked||!verified||pending||unknown||rows.filter(row=>row.voice_id!==null&&row.status!=='deleted').length>=limits.max_voices;
  const validDraft=unicodeText(name,256)&&unicodeText(prompt,2000)&&name.trim()&&prompt.trim();
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;epoch.current++;};},[]);
  useEffect(()=>{onBusyChange?.(localBusy);return()=>onBusyChange?.(false);},[localBusy,onBusyChange]);
  useEffect(()=>{onReadyChange?.(selectedReady);return()=>onReadyChange?.(false);},[selectedReady,onReadyChange]);

  const upsert=useCallback(value=>{
    if(!record(value))throw new Error('invalid_prompt_voice_record');
    setRows(previous=>value.status==='deleted'?previous.filter(row=>row.request_id!==value.request_id)
      :[value,...previous.filter(row=>row.request_id!==value.request_id)]);
    setUnconfirmed(previous=>previous?.request_id===value.request_id?null:previous);
    if(value.status==='ready'){setNotice('생성 음성 저장 완료 · 사용할 음성을 선택해 주세요.');}
    return value;
  },[]);

  const refresh=useCallback(async signal=>{
    const current=++epoch.current;
    const data=await api('',{signal});
    if(!data||!Array.isArray(data.voices)||!Array.isArray(data.requests)||!data.voices.every(record)||!data.requests.every(record)
      ||data.voices.some(row=>row.voice_id===null||row.status==='deleted')||data.requests.some(row=>row.voice_id!==null)
      ||new Set([...data.voices,...data.requests].map(row=>row.request_id)).size!==data.voices.length+data.requests.length)
      throw new Error('invalid_prompt_voice_list');
    if(mounted.current&&!signal?.aborted&&current===epoch.current){
      const listed=[...data.voices,...data.requests];
      const unresolved=latest.current.unconfirmed;
      setRows(previous=>{
        const preserved=unresolved?previous.filter(row=>row.request_id===unresolved.request_id&&!listed.some(next=>next.request_id===row.request_id)):[];
        return [...listed,...preserved];
      });
      setVerified(true);
      if(Number.isSafeInteger(data.limits?.max_voices)&&data.limits.max_voices>0)setLimits(previous=>({...previous,max_voices:data.limits.max_voices}));
    }
  },[]);
  useEffect(()=>{
    if(disabled||!available)return;
    const controller=new AbortController();setLoading(true);setError('');
    refresh(controller.signal).catch(()=>{if(!controller.signal.aborted){setVerified(false);setError('생성 음성 목록 확인 실패 · 새로고침 필요');}})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>{controller.abort();setLoading(false);};
  },[disabled,available,refresh]);
  useEffect(()=>{
    if(disabled||!available||busy||loading||pollPaused||!pending)return;
    if(pollCount.current>=40){setPollPaused(true);return;}
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      pollCount.current++;
      try{
        const targets=latest.current.rows.filter(row=>pendingStatus(row.status));
        for(const row of targets){
          const data=await api('/requests/'+encodeURIComponent(row.request_id),{signal:controller.signal});
          if(!controller.signal.aborted&&mounted.current){if(data.request_id!==row.request_id)throw new Error('request_mismatch');upsert(data);}
        }
        pollFailures.current=0;
      }catch{if(!controller.signal.aborted){pollFailures.current++;setError('생성·삭제 상태 확인 실패 · 같은 요청의 결과를 확인해 주세요.');if(pollFailures.current>=3)setPollPaused(true);else setPollTick(value=>value+1);}}
    },1500);
    return()=>{clearTimeout(timer);controller.abort();};
  },[disabled,available,busy,loading,pollPaused,pending,rows,pollTick,upsert]);

  async function check(request_id){
    if(locked||operation.current)return;
    operation.current=true;setBusy(true);setError('');epoch.current++;
    try{
      const data=await api('/requests/'+encodeURIComponent(request_id));
      if(data.request_id!==request_id)throw new Error('request_mismatch');
      upsert(data);pollCount.current=0;pollFailures.current=0;setPollPaused(false);
    }catch{setError('요청 결과 확인 실패 · 새로 생성하지 말고 결과 확인을 다시 시도해 주세요.');}
    finally{operation.current=false;if(mounted.current)setBusy(false);}
  }
  async function create(){
    if(createLocked||operation.current||!validDraft)return;
    const draft={name,prompt};
    if(unconfirmed&&sameDraft(unconfirmed,draft))return check(unconfirmed.request_id);
    const request={request_id:crypto.randomUUID(),...draft};
    operation.current=true;setBusy(true);setError('');setNotice('');setUnconfirmed(request);epoch.current++;
    try{
      const data=await api('',{method:'POST',body:request});
      if(data.request_id!==request.request_id||data.name!==request.name||data.prompt!==request.prompt)throw new Error('request_mismatch');
      upsert(data);pollCount.current=0;pollFailures.current=0;setPollPaused(false);
    }catch(error){
      if(error.creation_outcome==='not_submitted'&&error.request_id===request.request_id){
        setUnconfirmed(previous=>previous?.request_id===request.request_id?null:previous);
        setError('생성 요청이 거절되었습니다. 입력과 계정 상태를 확인해 주세요.');
      }else setError('생성 결과 확인 필요 · 같은 요청의 결과를 확인해 주세요.');
    }
    finally{operation.current=false;if(mounted.current)setBusy(false);}
  }
  async function remove(row){
    if(locked||operation.current||confirmDelete!==row.voice_id)return;
    operation.current=true;setBusy(true);setError('');setNotice('');epoch.current++;
    try{
      const data=await api('/'+encodeURIComponent(row.voice_id),{method:'DELETE'});
      if(!record(data)||data.request_id!==row.request_id||data.voice_id!==row.voice_id)throw new Error('delete_mismatch');
      upsert(data);setConfirmDelete(null);
      if(data.status==='deleted')setNotice('생성 음성 삭제 완료');
      else if(['delete_failed','delete_unknown'].includes(data.status))setError('삭제 확인 필요 · 음성 기록은 유지됩니다.');
    }catch{setUnconfirmed({...row,operation:'delete'});setError('삭제 결과 확인 필요 · 음성 기록은 유지됩니다.');}
    finally{operation.current=false;if(mounted.current)setBusy(false);}
  }
  async function reload(){
    if(locked||operation.current)return;
    operation.current=true;setLoading(true);setError('');
    try{await refresh();pollCount.current=0;pollFailures.current=0;setPollPaused(false);}
    catch{setVerified(false);setError('생성 음성 목록 확인 실패 · 이전 기록은 유지됩니다.');}
    finally{operation.current=false;if(mounted.current)setLoading(false);}
  }
  return <section className="voice-library prompt-voice" data-testid="prompt-voice-settings" aria-label="설명으로 만든 음성">
    <div className="voice-library-heading"><h3>저장된 생성 음성</h3><button className="text-button" disabled={locked} onClick={reload}>생성 음성 새로고침</button></div>
    {!available&&<p className="subtle">생성 음성 연결 설정 확인 필요</p>}
    {error&&<p role="alert">{error}</p>}
    {(loading||busy||notice)&&<p className="voice-library-notice" role="status">{loading?'생성 음성 목록 확인 중':busy?'요청 처리 중':notice}</p>}
    {pollPaused&&<p className="subtle" role="status">자동 상태 확인 중지 · 요청 결과 확인 필요</p>}
    {unconfirmed&&<div className="registered-voice"><strong>요청 결과 확인 필요</strong>
      <button className="text-button" disabled={locked} onClick={()=>check(unconfirmed.request_id)}>요청 결과 확인</button></div>}
    {verified&&!rows.length&&!unconfirmed&&<p className="subtle">저장된 생성 음성 없음</p>}
    {rows.map(row=><article className="registered-voice" key={row.request_id}>
      <div className="voice-library-heading"><h3>{row.name}</h3><span>{statuses[row.status]}</span></div>
      <textarea aria-label={row.name+' 음성 설명'} value={row.prompt} readOnly rows={2}/>
      <div className="voice-library-actions">
        {row.status==='ready'&&<button className="primary" disabled={locked||pending||!verified||unconfirmed?.voice_id===row.voice_id||selected===row.voice_id}
          onClick={()=>onSelect(row.voice_id)}>{selected===row.voice_id?'선택됨':'이 생성 음성 선택'}</button>}
        {row.status!=='ready'&&<button className="text-button" disabled={locked} onClick={()=>check(row.request_id)}>결과 확인</button>}
        {row.voice_id&&confirmDelete!==row.voice_id&&<button className="text-button" disabled={locked||pending||unknown||!verified} onClick={()=>setConfirmDelete(row.voice_id)}>생성 음성 삭제</button>}
      </div>
      {confirmDelete===row.voice_id&&row.voice_id&&<div className="voice-delete-confirm"><p className="subtle">이 생성 음성을 삭제할까요?</p>
        <button className="secondary" disabled={locked||pending||unknown||!verified} onClick={()=>remove(row)}>삭제 확인</button>
        <button className="text-button" disabled={locked} onClick={()=>setConfirmDelete(null)}>취소</button></div>}
    </article>)}
    <section className="voice-registration" aria-label="새 생성 음성">
      <h3>새 음성 생성</h3>
      <label>음성 이름<input aria-label="생성 음성 이름" value={name} disabled={locked||pending} onChange={e=>setName(e.target.value)}/></label>
      <p className="prompt-voice-count">{Array.from(name).length} / 256자</p>
      <label>목소리 설명<textarea aria-label="목소리 설명" rows={4} value={prompt} disabled={locked||pending} onChange={e=>setPrompt(e.target.value)}/></label>
      <p className="prompt-voice-count">{Array.from(prompt).length} / 2,000자</p>
      <p className="subtle">이름·설명과 생성 음성은 계정별로 서버에 저장</p>
      <button className="primary" disabled={createLocked||!validDraft} onClick={create}>생성하고 저장</button>
    </section>
  </section>;
}
