import React,{useEffect,useRef,useState} from 'react';

const MAX_BYTES=10*1024*1024;
const MAX_AUTO_POLLS=30;
const errors={voice_auth_error:'계정 인증 실패',voice_not_found:'등록 목소리를 찾을 수 없음',
  voice_conflict:'목소리 상태가 변경됨 · 목록 새로고침 필요',voice_busy:'목소리 처리 중 · 잠시 후 다시 시도',
  voice_too_large:'파일 크기 제한: 10MB',voice_format_error:'WAV·WebM·MP3·M4A 파일만 등록 가능',
  voice_conversation_active:'대화 종료 후 사용 가능',invalid_voice_transcript:'대사를 1~2000자로 입력',
  invalid_voice_name:'이름을 1~80자로 입력',voice_service_unavailable:'음성 등록 서버 연결 실패',
  voice_config_error:'계정·서버 연결 설정 확인 필요',voice_selection_mismatch:'목소리 선택 확인 실패',
  invalid_voice_response:'서버 응답 확인 실패'};
const statusText={processing:'전사 중',review:'대사 확인 필요',ready:'저장 완료',error:'등록 실패'};
const languageNames={ko:'한국어',ja:'일본어',en:'영어',zh:'중국어',es:'스페인어',fr:'프랑스어',de:'독일어',
  ru:'러시아어',pt:'포르투갈어',it:'이탈리아어',ar:'아랍어',vi:'베트남어',th:'태국어',id:'인도네시아어'};
const mediaType=file=>file.type||({wav:'audio/wav',webm:'audio/webm',mp3:'audio/mpeg',m4a:'audio/mp4'})[file.name?.split('.').pop()?.toLowerCase()]||'';

async function api(path='',{method='GET',body,raw,type,signal,mode}={}) {
  const controller=new AbortController();
  const abort=()=>controller.abort();
  signal?.addEventListener('abort',abort,{once:true});
  const timer=setTimeout(abort,35000);
  try {
    const query=mode?(path.includes('?')?'&':'?')+'mode='+encodeURIComponent(mode):'';
    const response=await fetch('/api/voices'+path+query,{method,signal:controller.signal,
      headers:raw?{'Content-Type':type}:body?{'Content-Type':'application/json'}:{},
      body:raw|| (body?JSON.stringify(body):undefined)});
    const result=await response.json();
    if(!response.ok)throw new Error(errors[result.error]||'음성 등록 요청 실패 · 목록을 다시 확인');
    return result;
  } catch(error) {
    if(error.name==='AbortError')throw error;
    throw new Error(error.message?.includes(' · ')||Object.values(errors).includes(error.message)?error.message:'음성 등록 서버 연결 실패');
  } finally {clearTimeout(timer);signal?.removeEventListener('abort',abort);}
}

function VoiceItem({voice,selected,disabled,onAction,fixedModel}) {
  const [draft,setDraft]=useState(voice.transcript||'');
  const [chosen,setModel]=useState(selected?.tts_model||'qwen-1.7b');
  const model=fixedModel||chosen;
  const [editing,setEditing]=useState(false),[confirmDelete,setConfirmDelete]=useState(false);
  const editorOpen=voice.status==='review'||editing;
  const language=typeof voice.detected_language==='string'&&voice.detected_language.trim()===voice.detected_language&&/^[a-z]{2,3}$/.test(voice.detected_language)
    ?languageNames[voice.detected_language]||voice.detected_language:null;
  useEffect(()=>setDraft(voice.transcript||''),[voice.voice_id,voice.revision,voice.status]);
  useEffect(()=>{if(selected)setModel(selected.tts_model);},[selected?.tts_model]);
  useEffect(()=>{if(voice.status==='ready')setEditing(false);},[voice.status]);
  const current=selected?.revision===voice.revision&&selected?.tts_model===model;
  return <article className={'registered-voice'+(selected?' selected':'')} aria-label={'등록 목소리 '+voice.name}>
    <div className="voice-library-heading"><strong>{voice.name}</strong><span>{selected?'현재 선택 · ':''}{statusText[voice.status]||'상태 확인 필요'}</span></div>
    <p className="subtle">{Number.isFinite(voice.duration_s)?voice.duration_s.toFixed(1)+'초 · ':''}버전 {voice.revision}{selected?' · 현재 선택 버전 '+selected.revision:''}</p>
    {language&&<p className="subtle" data-testid="detected-language">감지 언어 · {language}</p>}
    {voice.status==='error'&&<p role="alert">음성 처리 실패 · 파일을 확인한 뒤 다시 등록</p>}
    {['review','ready'].includes(voice.status)&&editorOpen&&<div className="voice-editor">
      <label>대사 확인<textarea aria-label={voice.name+' 대사 확인'} value={draft} maxLength={2000} rows={3}
        disabled={disabled} onChange={e=>setDraft(e.target.value)}/></label>
      <button className="secondary" disabled={disabled||!draft.trim()||(voice.status==='ready'&&draft.trim()===voice.transcript)}
        onClick={async()=>{if(await onAction('transcript',voice,draft))setEditing(false);}}>대사 저장</button>
      {voice.status==='ready'&&<button className="text-button" disabled={disabled} onClick={()=>{setDraft(voice.transcript);setEditing(false);}}>수정 취소</button>}
    </div>}
    {voice.status==='ready'&&<div className="voice-library-apply">
      <label>재생 모델<select aria-label={voice.name+' 재생 모델'} value={model} disabled={disabled||!!fixedModel} onChange={e=>setModel(e.target.value)}>
        {!fixedModel&&<option value="qwen-0.6b">Qwen3-TTS 0.6B</option>}<option value="qwen-1.7b">Qwen3-TTS 1.7B</option>
      </select></label>
      <button className="primary" disabled={disabled||draft.trim()!==voice.transcript||current}
        onClick={()=>onAction('select',voice,model)}>{current?'선택됨':'이 목소리로 재생'}</button>
    </div>}
    <div className="voice-library-actions">
      {voice.status==='ready'&&!editing&&<button className="text-button" disabled={disabled} onClick={()=>setEditing(true)}>대사 수정</button>}
      {!confirmDelete&&<button className="text-button" disabled={disabled||voice.status==='processing'} onClick={()=>setConfirmDelete(true)}>삭제</button>}
    </div>
    {confirmDelete&&<div className="voice-delete-confirm">
      <p className="subtle">등록 음성과 대사를 삭제합니다.{selected?' 선택 중인 목소리를 삭제하면 기본 목소리로 돌아갑니다.':''}</p>
      <div className="voice-library-actions"><button className="secondary" disabled={disabled} onClick={()=>onAction('delete',voice)}>목소리 삭제</button>
        <button className="text-button" disabled={disabled} onClick={()=>setConfirmDelete(false)}>취소</button></div>
    </div>}
  </article>;
}

export default function VoiceLibrary({s,disabled,mode,onBusyChange}) {
  const [open,setOpen]=useState(false),[voices,setVoices]=useState([]),[selection,setSelection]=useState(()=>s.custom_voice_selection||null);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[name,setName]=useState('');
  const [loading,setLoading]=useState(false),[notice,setNotice]=useState(''),[newOpen,setNewOpen]=useState(false);
  const [pollPaused,setPollPaused]=useState(false),[loaded,setLoaded]=useState(false);
  const [pollRetry,setPollRetry]=useState(0);
  const [source,setSource]=useState(null),[preview,setPreview]=useState(''),[duration,setDuration]=useState(null);
  const [recording,setRecording]=useState(false),[micPending,setMicPending]=useState(false),[seconds,setSeconds]=useState(0);
  const recordingRef=useRef(null),streamRef=useRef(null),timerRef=useRef(null),tickRef=useRef(null);
  const captureEpoch=useRef(0),mounted=useRef(true),live=useRef({});
  const operationRef=useRef(false),readEpoch=useRef(0),pollCount=useRef(0),pollFailures=useRef(0);
  const available=s.voice_library_available===true;
  const fixedModel=s.tts_model_choices?.length===1&&s.tts_model_choices[0]==='qwen-1.7b'?'qwen-1.7b':null;
  const locked=disabled||s.active||s.stopping||s.checking||busy||loading||micPending||recording;
  live.current={disabled:disabled||s.active||s.stopping||s.checking||!open||!newOpen||!available};
  const voiceApi=(path='',options={})=>api(path,{...options,mode});
  useEffect(()=>{onBusyChange?.(!!(busy||loading||micPending||recording));return()=>onBusyChange?.(false);},
    [busy,loading,micPending,recording,onBusyChange]);
  useEffect(()=>{readEpoch.current++;setSelection(s.custom_voice_selection||null);},
    [mode,s.custom_voice_selection?.voice_id,s.custom_voice_selection?.revision,s.custom_voice_selection?.tts_model]);

  function cleanTracks(){streamRef.current?.getTracks().forEach(track=>track.stop());streamRef.current=null;clearTimeout(timerRef.current);clearInterval(tickRef.current);}
  function stopRecording(discard=false){
    captureEpoch.current++;
    const current=recordingRef.current;
    if(current){current.discard ||= discard;if(current.recorder.state!=='inactive')current.recorder.stop();}
    cleanTracks();
    if(mounted.current){setRecording(false);setMicPending(false);}
  }
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;stopRecording(true);};},[]);
  useEffect(()=>{if(disabled||s.active||s.stopping||!open||!newOpen)stopRecording(true);},[disabled,s.active,s.stopping,open,newOpen]);
  useEffect(()=>{
    if(!source){setPreview('');return;}
    const url=URL.createObjectURL(source);setPreview(url);
    return()=>URL.revokeObjectURL(url);
  },[source]);

  async function refresh(signal){
    const epoch=++readEpoch.current;
    const data=await voiceApi('',{signal});
    if(mounted.current&&!signal?.aborted&&epoch===readEpoch.current){setVoices(data.voices);setSelection(data.selection);setLoaded(true);}
    return data;
  }
  useEffect(()=>{
    if(!open||!available||disabled||s.active||s.stopping||s.checking)return;
    const controller=new AbortController();setLoading(true);setError('');
    refresh(controller.signal).catch(e=>{if(!controller.signal.aborted)setError(e.message);})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return()=>{controller.abort();setLoading(false);};
  },[open,available,disabled,s.active,s.stopping,s.checking]);
  useEffect(()=>{
    if(!open||disabled||s.active||s.stopping||s.checking||busy||loading||pollPaused||!voices.some(v=>v.status==='processing'))return;
    if(pollCount.current>=MAX_AUTO_POLLS){setPollPaused(true);return;}
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      pollCount.current++;
      try{
        await refresh(controller.signal);
        if(!controller.signal.aborted){pollFailures.current=0;setError('');}
      }catch(e){if(!controller.signal.aborted){
        const failures=++pollFailures.current;
        const reason=e.name==='AbortError'?'목록 요청 시간 초과':e.message;
        setError(reason+(failures<3?' · 상태 확인 자동 재시도 '+failures+'/3':''));
        if(failures>=3)setPollPaused(true);else setPollRetry(value=>value+1);
      }}
    },1500);
    return()=>{clearTimeout(timer);controller.abort();};
  },[voices,open,disabled,s.active,s.stopping,s.checking,busy,loading,pollPaused,pollRetry]);

  function chooseFile(file){
    setError('');setDuration(null);
    if(!file){setSource(null);return;}
    if(file.size>MAX_BYTES){setError('파일 크기 제한: 10MB');setSource(null);return;}
    if(!['audio/wav','audio/x-wav','audio/wave','audio/webm','video/webm','audio/mpeg','audio/mp3','audio/mp4','audio/x-m4a'].includes(mediaType(file).split(';')[0])){
      setError('WAV·WebM·MP3·M4A 파일만 등록 가능');setSource(null);return;
    }
    setSource(file);
  }

  async function beginRecording(){
    if(locked||!available)return;
    if(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==='undefined'){
      setError('이 브라우저에서 녹음할 수 없음 · 음성 파일 선택');return;
    }
    const epoch=++captureEpoch.current;setError('');setMicPending(true);
    try{
      const stream=await navigator.mediaDevices.getUserMedia({audio:true});
      if(epoch!==captureEpoch.current||live.current.disabled||!mounted.current){stream.getTracks().forEach(t=>t.stop());return;}
      streamRef.current=stream;
      const mime=['audio/webm;codecs=opus','audio/webm','audio/mp4'].find(t=>MediaRecorder.isTypeSupported(t));
      const recorder=new MediaRecorder(stream,mime?{mimeType:mime}:{});
      const current={recorder,parts:[],bytes:0,discard:false,started:performance.now()};recordingRef.current=current;
      recorder.ondataavailable=e=>{
        if(current.discard||!e.data.size)return;
        current.bytes+=e.data.size;
        if(current.bytes>MAX_BYTES){setError('녹음 크기 제한: 10MB');stopRecording(true);return;}
        current.parts.push(e.data);
      };
      recorder.onerror=()=>{if(mounted.current)setError('녹음 실패 · 마이크 권한과 장치 확인');stopRecording(true);};
      recorder.onstop=()=>{
        cleanTracks();recordingRef.current=null;
        if(!mounted.current)return;
        setRecording(false);setMicPending(false);
        const elapsed=Math.min(30,(performance.now()-current.started)/1000);
        if(current.discard)return;
        if(elapsed<3){setError('3초 이상 녹음해 주세요.');return;}
        const blob=new Blob(current.parts,{type:recorder.mimeType||mime||'audio/webm'});
        if(!blob.size){setError('녹음된 소리가 없습니다.');return;}
        setSource(blob);setDuration(elapsed);
      };
      setSource(null);setDuration(null);setSeconds(0);setRecording(true);setMicPending(false);recorder.start(250);
      tickRef.current=setInterval(()=>setSeconds(Math.min(30,(performance.now()-current.started)/1000)),200);
      timerRef.current=setTimeout(()=>stopRecording(false),30000);
    }catch(e){cleanTracks();if(mounted.current){setMicPending(false);setRecording(false);setError('녹음 실패 · 마이크 권한과 장치 확인');}}
  }

  async function upload(){
    if(locked||operationRef.current||!source||!name.trim())return;
    if(duration!==null&&(duration<3||duration>30)){setError('음성 길이는 3~30초여야 합니다.');return;}
    operationRef.current=true;readEpoch.current++;setBusy('음성 업로드 중');setError('');setNotice('');
    try{
      const voice=await voiceApi('?name='+encodeURIComponent(name.trim()),{method:'POST',raw:source,type:mediaType(source)});
      setVoices(previous=>[voice,...previous.filter(v=>v.voice_id!==voice.voice_id)]);setSource(null);setDuration(null);setName('');
      setNewOpen(false);setNotice('업로드 완료 · 등록 진행에서 대사를 확인해 주세요.');pollCount.current=0;pollFailures.current=0;setPollPaused(false);
    }catch(e){setError(e.name==='AbortError'?'등록 요청 시간 초과 · 목록을 확인한 뒤 다시 시도':e.message);}
    finally{operationRef.current=false;if(mounted.current)setBusy(false);}
  }
  async function action(kind,voice,value){
    if(locked||operationRef.current)return false;
    operationRef.current=true;readEpoch.current++;
    setBusy(({transcript:'대사 저장 중',select:'목소리 선택 중',delete:'목소리 삭제 중',default:'기본 목소리로 변경 중'})[kind]||'목록 확인 중');setError('');setNotice('');
    try{
      if(kind==='select'){
        const data=await voiceApi('/selection',{method:'PUT',body:{voice_id:voice.voice_id,revision:voice.revision,tts_model:value}});setSelection(data.selection);setNotice('목소리 선택 완료 · 다음 대화부터 적용');
      }else if(kind==='default'){
        const data=await voiceApi('/selection',{method:'PUT',body:{voice_id:null}});setSelection(data.selection);setNotice('기본 목소리 선택 완료');
      }else if(kind==='delete'){
        const data=await voiceApi('/'+voice.voice_id,{method:'DELETE'});setSelection(data.selection);setVoices(previous=>previous.filter(v=>v.voice_id!==voice.voice_id));setNotice('목소리 삭제 완료');
      }else if(kind==='transcript'){
        const updated=await voiceApi('/'+voice.voice_id,{method:'PATCH',body:{transcript:value.trim()}});
        setVoices(previous=>previous.map(v=>v.voice_id===updated.voice_id?updated:v));setNotice('저장 완료 · 저장된 목소리에서 선택할 수 있습니다.');
        // Revalidate the immutable selected revision without treating a GET failure as a failed save.
        try{await refresh();}catch{setError('대사 저장 완료 · 목록 새로고침으로 선택 상태를 확인해 주세요.');}
      }else {await refresh();pollCount.current=0;pollFailures.current=0;setPollPaused(false);setNotice('목록 확인 완료');}
      return true;
    }catch(e){setError(e.name==='AbortError'?'요청 시간 초과 · 목록 새로고침 필요':e.message);return false;}
    finally{operationRef.current=false;if(mounted.current)setBusy(false);}
  }

  return <details className="voice-library" onToggle={e=>{if(e.target===e.currentTarget)setOpen(e.currentTarget.open);}}>
    <summary>목소리 등록</summary>
    {!available?<p className="subtle">계정·서버 연결 설정 확인 필요</p>:<>
      {s.active&&<p className="subtle">대화 종료 후 녹음·등록·선택 가능</p>}
      {error&&<p role="alert">{error}</p>}
      {s.voice_library_status==='error'&&<p role="alert">목소리 선택 확인 실패 · 새로고침 전 서버 음성 대화 차단</p>}
      {(busy||loading||notice)&&<p className="voice-library-notice" role="status">{busy|| (loading?'목록 불러오는 중':notice)}</p>}
      <section aria-label="저장된 목소리">
        <div className="voice-library-heading"><h3>저장된 목소리</h3><button className="text-button" disabled={locked} onClick={()=>action('refresh')}>목록 새로고침</button></div>
        {loaded&&!voices.some(v=>v.status==='ready')&&<p className="subtle">저장된 목소리 없음</p>}
        {voices.filter(v=>v.status==='ready').map(voice=><VoiceItem key={voice.voice_id} voice={voice} fixedModel={fixedModel} selected={selection?.voice_id===voice.voice_id?selection:null} disabled={locked} onAction={action}/>)}
        {loaded&&<p className="subtle">{selection?'등록 목소리 선택 중':'기본 목소리 선택 중'}</p>}
        <button className="text-button" disabled={locked||!selection} onClick={()=>action('default')}>기본 목소리로 복귀</button>
        <p className="subtle">선택한 목소리는 현재 대화 모델의 개인 음성에 적용<br/>기본 음성에는 등록 목소리를 사용하지 않음</p>
      </section>
      {voices.some(v=>v.status!=='ready')&&<section aria-label="등록 진행">
        <h3>등록 진행</h3>
        {pollPaused&&<p role="status">자동 상태 확인 중지 · 목록 새로고침으로 확인해 주세요. 다시 등록할 필요는 없습니다.</p>}
        {voices.filter(v=>v.status!=='ready').map(voice=><VoiceItem key={voice.voice_id} voice={voice} selected={null} disabled={locked} onAction={action}/>)}
      </section>}
      <details className="voice-registration" open={newOpen} onToggle={e=>{if(e.target===e.currentTarget)setNewOpen(e.currentTarget.open);}}>
      <summary>새 목소리 등록</summary>
      <p className="subtle">WAV·WebM·MP3·M4A · 3~30초 · 최대 10MB<br/>언어 자동 감지 · 원문 대사 확인<br/>등록 음성과 대사는 계정별로 서버에 저장</p>
      <label>목소리 이름<input aria-label="목소리 이름" maxLength={80} value={name} disabled={locked} onChange={e=>setName(e.target.value)}/></label>
      <label>음성 파일<input aria-label="음성 파일" type="file" accept=".wav,.webm,.mp3,.m4a,audio/*" disabled={locked}
        onChange={e=>{chooseFile(e.target.files?.[0]);e.target.value='';}}/></label>
      <div className="voice-library-actions"><button className="secondary" disabled={locked} onClick={beginRecording}>녹음 시작</button>
        <button className="secondary" disabled={!recording} onClick={()=>stopRecording(false)}>녹음 종료</button>
        <span role="status">{micPending?'마이크 권한 확인 중':recording?'녹음 중 · '+seconds.toFixed(1)+' / 30초':''}</span></div>
      {preview&&<audio aria-label="등록 전 음성 미리듣기" src={preview} controls preload="metadata"
        onLoadedMetadata={e=>{if(Number.isFinite(e.currentTarget.duration))setDuration(e.currentTarget.duration);}}/>}
      {duration!==null&&<p className="subtle">선택 음성 · {duration.toFixed(1)}초</p>}
      <button className="primary" disabled={locked||!source||!name.trim()||(duration!==null&&(duration<3||duration>30))} onClick={upload}>{busy==='음성 업로드 중'?'업로드 중':'등록'}</button>
      </details>
    </>}
  </details>;
}
