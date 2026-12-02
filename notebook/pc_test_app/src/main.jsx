import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';
import SceneAnalysis from './SceneAnalysis';
import HandTest from './HandTest';
import VoiceModelSelect from './VoiceModelSelect';
import VoiceLibrary from './VoiceLibrary';
import ResponseLatency from './ResponseLatency';
import MemorySave from './MemorySave';
import ConversationMode, {conversationState} from './ConversationMode';
import ConversationVoice, {voiceState,voiceLabel,voiceBusy} from './ConversationVoice';

const MODES = {idle:'대기 중',connecting:'연결 중',listening:'듣는 중',thinking:'응답 준비 중',speaking:'응답 재생 중',closing:'대화 종료 중',saving:'대화 저장 중',error:'연결 확인 필요'};
const EMPTY = {mode:'idle',active:false,pir:false,scene:'rest',camera_mode:'scene',config_ready:false,metrics:{},logs:[],transcripts:[],devices:[]};
function Icon({name,size=22}) {
  const paths = {mic:<><rect x="8" y="2" width="8" height="13" rx="4"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/></>,
    hand:<><path d="M8 12V5a2 2 0 0 1 4 0v7-9a2 2 0 0 1 4 0v9-7a2 2 0 0 1 4 0v10c0 5-3 7-7 7-3 0-5-2-7-5L2 12a2 2 0 0 1 3-2l3 3"/></>,
    eye:<><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></>,
    motion:<><circle cx="12" cy="12" r="2"/><path d="M7 7a7 7 0 0 0 0 10M17 7a7 7 0 0 1 0 10M3 3a13 13 0 0 0 0 18M21 3a13 13 0 0 1 0 18"/></>,
    play:<path d="m8 4 12 8-12 8Z"/>, end:<rect x="5" y="5" width="14" height="14" rx="3"/>,
    check:<path d="m5 12 4 4 10-10"/>, arrow:<path d="M5 12h14m-5-5 5 5-5 5"/>,
    book:<><path d="M12 5v16M2 3c4 0 7 0 10 2 3-2 6-2 10-2v16c-4 0-7 0-10 2-3-2-6-2-10-2Z"/></>,
    coffee:<><path d="M3 8h13v8a5 5 0 0 1-5 5H8a5 5 0 0 1-5-5ZM16 9h2a3 3 0 0 1 0 6h-2M6 2v3M11 2v3"/></>};
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]||paths.eye}</svg>;
}
function CameraPanel({s,send,disabled,canStop,commandError,live}) {
  const [index,setIndex]=useState(0),[tick,setTick]=useState(0);
  const real=s.camera_source==='real';
  const selected=s.camera_test_mode||'scene';
  const handMode=s.active||selected==='hand';
  const trialBusy=['collecting','running'].includes(s.analysis_test?.status)||s.analyzing||s.analysis_draining;
  useEffect(()=>{
    if(!real||disabled||handMode)return;
    const timer=setInterval(()=>setTick(n=>n+1),600);
    return()=>clearInterval(timer);
  },[real,disabled,handMode]);
  const labels={starting:'카메라 연결 중',ready:'영상 수신 중',hand:'영상 수신 중',open:'영상 수신 중',stop:'영상 수신 중',stale:'영상 지연',error:'카메라 연결 실패',off:'카메라 꺼짐'};
  return <div className="camera-panel">
    <div className="camera-test-modes" role="group" aria-label="카메라 시험 모드">
      {[['scene','상황 판단'],['hand','손바닥 테스트']].map(([mode,label])=><button key={mode} aria-pressed={(handMode?'hand':'scene')===mode} disabled={disabled||s.active||trialBusy} onClick={()=>send({type:'camera_test_mode',mode})}>{label}</button>)}
    </div>
    {s.active&&<p className="analysis-note camera-mode-note">대화 종료 후 {selected==='hand'?'손바닥 테스트로':'상황 판단으로'} 복귀</p>}
    <div className="camera-controls"><select aria-label="카메라 장치" value={index} disabled={disabled||s.active||real} onChange={e=>setIndex(Number(e.target.value))}>{[0,1,2,3].map(i=><option key={i} value={i}>카메라 {i}{i===0?' · 기본':''}</option>)}</select><button className="text-button" disabled={disabled||s.active} onClick={()=>send({type:'camera',source:real?'simulated':'real',index})}>{real?'카메라 끄기':'카메라 켜기'}</button></div>
    {handMode?<>
      <HandTest key={`${s.camera_hand_epoch}-${s.active}`} s={s} send={send} disabled={disabled} commandError={commandError}/>
      {s.active&&<button className="stop-button" disabled={!canStop} onClick={()=>send({type:'stop'})}><Icon name="hand"/><span>손바닥 STOP<small>{live?'출력 중단 · 대화 종료':'버튼으로도 중단 가능'}</small></span></button>}
    </>:<>{real&&<>
      <div className="camera-preview">{s.camera_preview&&!disabled?<img src={`/api/camera.jpg?t=${tick}`} alt="노트북 카메라 실시간 미리보기"/>:<span>{labels[s.camera_status]||'영상 준비 중'}</span>}</div>
      <p className="camera-state" role="status">{disabled?'영상 연결 확인 필요':labels[s.camera_status]||'영상 상태 확인 중'}</p>
    </>}<SceneAnalysis s={s} send={send} disabled={disabled} commandError={commandError}/></>}
  </div>;
}
function App() {
  const [s,setState]=useState(EMPTY),[connected,setConnected]=useState(false),[error,setError]=useState('');
  const [conversationPending,setConversationPending]=useState(null);
  const [voicePending,setVoicePending]=useState(null),[libraryBusy,setLibraryBusy]=useState(false);
  const [promptBusy,setPromptBusy]=useState(false),[promptReady,setPromptReady]=useState(false);
  const socket=useRef(null),retry=useRef(null),alive=useRef(true),scroll=useRef(null),lastState=useRef(0);
  useEffect(()=>{
    alive.current=true;
    const connect=()=>{
      if(!alive.current)return;
      const ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws`);
      socket.current=ws;
      lastState.current=Date.now();
      ws.onmessage=event=>{
        if(socket.current!==ws)return;
        try {const data=JSON.parse(event.data); if(data.type==='state'){lastState.current=Date.now();setState(data);setConnected(true);} else if(data.type==='error')setError(data.message);}catch{}
      };
      ws.onclose=()=>{if(socket.current===ws){setConnected(false);if(alive.current)retry.current=setTimeout(connect,1200);}};
      ws.onerror=()=>ws.close();
    };
    const watchdog=setInterval(()=>{if(socket.current&&Date.now()-lastState.current>4000){setConnected(false);socket.current.close();}},1000);
    connect();return()=>{alive.current=false;clearInterval(watchdog);clearTimeout(retry.current);socket.current?.close();};
  },[]);
  useEffect(()=>{scroll.current?.scrollTo({top:scroll.current.scrollHeight,behavior:'smooth'});},[s.transcripts.length]);
  const send=message=>{setError('');if(socket.current?.readyState===WebSocket.OPEN)socket.current.send(JSON.stringify(message));else setError('프로그램 재연결 중');};
  const option=change=>send({type:'options',...change});
  const disabled=!connected, hand=s.active||s.camera_test_mode==='hand'||s.camera_mode==='hand';
  const canStop=connected&&s.active&&!s.stopping&&['listening','thinking','speaking'].includes(s.mode);
  const conversation=conversationState(s),conversationUnavailable=(s.diagnostic===true||s.conversation_schema!==undefined||s.conversation_mode!==undefined)&&!conversation.known;
  const voice=voiceState(s),voiceWork=libraryBusy||promptBusy||!!s.prompt_voice_busy||!!s.voice_library_busy;
  const voiceWaiting=conversationPending!==null||voicePending!==null;
  const settingDisabled=disabled||voiceBusy(s)||voiceWork||voiceWaiting;
  const voiceSettingsDisabled=settingDisabled||conversationUnavailable||!voice.cloned;
  const scopedVoice={...s,output:voice.cloned?'cosyvoice_tts':'realtime_audio',
    tts_model:voice.profile?.tts_model,custom_voice_selection:voice.profile?.selection??null};
  const promptUnavailable=voice.profile?.kind==='prompt'&&(!voice.ready||!promptReady);
  const saving=s.mode==='saving',closing=s.mode==='closing',micClosed=saving||closing,voiceActive=s.active&&!micClosed;
  const ms=key=>s.metrics[key]===undefined?'—':s.metrics[key]>=1000?`${(s.metrics[key]/1000).toFixed(2)} s`:`${s.metrics[key]} ms`;
  const time=at=>new Date(at).toLocaleTimeString('en-GB',{hour12:false,timeZone:'Asia/Seoul'});
  const exportLogs=()=>{
    const blob=new Blob([JSON.stringify({exported_at:new Date().toISOString(),simulation:s.camera_source!=='real',metrics:s.metrics,events:s.logs},null,2)],{type:'application/json'});
    const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='mindmate-test-log.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  return <div className="shell">
    <header className="topbar"><a className="brand" href="/" aria-label="MindMate 홈"><span className="brandmark">m<span>·</span></span>MindMate</a><span className={`connection ${connected?'online':''}`} role="status"><i/>{connected?'프로그램 연결됨':'다시 연결 중'}</span></header>
    <main>
      <div className="hero"><div><h1>MindMate 테스트</h1><span className="eyebrow">{s.diagnostic?'진단 모드 · 자동 알림 꺼짐':'센서 모의 입력 · 실제 음성 대화'}</span></div><div className="account"><div className="avatar">M</div><div><strong>{s.account || '계정 미설정'}</strong><span>MindMate 계정</span></div></div></div>
      {(!connected||error||s.config_error||s.notice)&&<div className="notice" role="alert">{!connected?'프로그램 연결 끊김 · 재연결 중에는 조작 불가':error||s.config_error||s.notice}</div>}
      <div className="workspace"><section className="controls" aria-label="시험 조작">
        <div className={`sensor-grid ${s.diagnostic?'diagnostic-grid':''}`}>
          <article className="card sensor-card"><div className="card-head"><h2>PIR 입력</h2><span className="pill">모의</span></div><div className={`sensor-symbol ${s.pir?'on':''}`}><Icon name="motion" size={32}/></div><div className="toggle-row"><div><strong>{s.pir?'있음':'없음'}</strong></div><button className={`switch ${s.pir?'on':''}`} role="switch" aria-label="PIR 있음" aria-checked={s.pir} disabled={disabled} onClick={()=>send({type:'pir',present:!s.pir})}><span/></button></div><div className="footnote">모의 입력 · 실제 PIR 지연·감도 미적용</div></article>
          <article className={`card sensor-card camera ${hand?'hand-mode':''}`}><div className="card-head"><h2>{hand?'손바닥 감지':'상황 판단'}</h2><span className="pill">{s.camera_source==='real'?'실제 카메라':'모의'}</span></div>
            {s.diagnostic&&<CameraPanel s={s} send={send} disabled={disabled} canStop={canStop} commandError={error} live={conversation.live}/>}
            {s.camera_source!=='real'&&!s.diagnostic&&(hand?<div className="hand-content"><p>대화 중 · STOP 입력 대기</p><button className="stop-button" disabled={!canStop} onClick={()=>send({type:'stop'})}><Icon name="hand" size={28}/><span>손바닥 STOP<small>답변만 멈추고 계속 듣기</small></span></button></div>:<><div className="scene-buttons" role="group" aria-label="모의 카메라 상황"><button aria-pressed={s.scene==='rest'} disabled={disabled} onClick={()=>send({type:'scene',scene:'rest'})}><Icon name="coffee" size={26}/>노는 중<small>휴식 · 휴대폰</small></button><button aria-pressed={s.scene==='study'} disabled={disabled} onClick={()=>send({type:'scene',scene:'study'})}><Icon name="book" size={26}/>공부 중<small>독서 · 필기 · PC</small></button></div><div className="footnote">영상·VLM 대신 선택 상태 사용</div></>)}
          </article>
        </div>
        <div className={`decision ${s.sensor_pass?'pass':''}`}><span className="decision-icon"><Icon name={s.sensor_pass?'check':'eye'} size={19}/></span><div><strong>{s.decision||'PIR 없음 · 보류'}</strong>{!s.diagnostic&&<span>자동 알림 조건: 허용시간 + PIR 있음 + 노는 중 + 알릴 Task</span>}</div></div>
        {!s.diagnostic&&<article className="card reminder-card" data-testid="reminder-card"><div className="section-title"><h2>Task 알림 시험</h2><label className="check-label"><input type="checkbox" checked={s.reminder_enabled||false} disabled={disabled||s.task_status!=='connected'} onChange={e=>send({type:'reminders',enabled:e.target.checked})}/>자동 알림</label></div>
          <p className="subtle">서버 기준 {s.server_time?time(s.server_time):'확인 중'} · 앱 연결 필요 · 알림 후 음성 입력 시작</p>
          {Array.isArray(s.tasks)?(s.tasks.length?s.tasks.map((t,index)=>{
            if(!t||typeof t!=='object'||Array.isArray(t))return <p className="empty-copy" key={index}>일정 상태 확인 필요</p>;
            const known=t.status==='pending'&&typeof t.overdue==='boolean';
            return <div className="task-preview" data-testid="reminder-task" key={t.task_id??index}>
              <strong>{typeof t.title==='string'?t.title:'제목 확인 필요'}</strong>
              {(!known||t.overdue)&&<p role="status" data-testid="reminder-task-state">{known?'지난 미완료 일정':'일정 상태 확인 필요'}</p>}
              <p>{typeof t.due_date==='string'?<>{t.due_date}{typeof t.due_time==='string'&&t.due_time?' '+t.due_time:''}{typeof t.timezone==='string'&&t.timezone?' ('+t.timezone+')':''}까지</>:'기한 확인 필요'}{t.reminder_not_before?` · ${time(t.reminder_not_before)}부터 알림`:''}</p>
              {t.delete_after_delivery&&<small>시험용 · PC 재생 완료 + 앱 표시 확인 후 Task 삭제</small>}
            </div>;
          }):<p className="empty-copy">미완료 일정 없음</p>):<p className="empty-copy">일정 목록 확인 필요</p>}
          <h3>전달 기록</h3>
          {Array.isArray(s.deliveries)?(s.deliveries.length?s.deliveries.map((d,index)=>{
            if(!d||typeof d!=='object'||Array.isArray(d))return <p className="empty-copy" key={index}>전달 상태 확인 필요</p>;
            const kind=Object.hasOwn(d,'kind')?d.kind:'reminder';
            const followup=kind==='followup',reminder=kind==='reminder';
            const followupState=d.status==='completed'?'질문 재생 완료':d.status==='playing'?'질문 재생 중':d.status==='preparing'?'질문 준비 중'
              :['interrupted','failed','cancelled'].includes(d.status)?'질문 재생 중단 또는 미완료':'전달 상태 확인 필요';
            return <div className="task-preview" data-testid="reminder-delivery" role="status" key={d.delivery_id??index}>
              <strong>{typeof d.title==='string'?d.title:'제목 확인 필요'}</strong>
              <p>{followup?'완료 확인 · '+followupState:reminder?(d.task_deleted_at?'양쪽 전달 완료 · Task 삭제 확인':d.status==='completed'?(d.mobile_received_at?'PC·앱 전달 완료':'PC 재생 완료 · 앱 표시 대기'):d.status==='playing'?'알림 재생 중':d.status==='preparing'?'알림 준비 중':typeof d.status==='string'?`재생 중단 또는 미완료 (${d.status}) · Task 유지`:'전달 상태 확인 필요'):'알림 유형 확인 필요'}</p>
              <small>{typeof d.occurred_at==='string'&&Number.isFinite(Date.parse(d.occurred_at))?time(d.occurred_at):'시각 확인 필요'}{reminder?' · '+(d.mobile_received_at?'앱 표시 확인됨':'앱 표시 대기'):''}</small>
            </div>;
          }):<p className="empty-copy">전달 기록 없음</p>):<p className="empty-copy">전달 기록 확인 필요</p>}
        </article>}
        <article className="card conversation"><div className="card-head"><h2>음성 대화</h2>{micClosed?<span className="analysis-note">마이크 꺼짐</span>:<span className="live-tag">실제 음성</span>}</div>
          <div className="voice-stage"><div className={`voice-orb ${voiceActive?'active':''} ${s.mode}`}><Icon name={micClosed?'end':'mic'} size={35}/><div className="waves"><b/><b/><b/><b/><b/></div></div><div className="voice-copy"><h3>{connected?MODES[s.mode]||s.mode:'연결 대기'}</h3>{voiceActive&&<span className="elapsed">{Math.floor(s.session_elapsed_s/60)}:{String(s.session_elapsed_s%60).padStart(2,'0')} · {conversationUnavailable?'음성 방식 확인 필요':voiceLabel(s)}</span>}</div></div>
          <div className="conversation-actions"><button className="primary" disabled={settingDisabled||!s.config_ready||conversationUnavailable||promptUnavailable} onClick={()=>send({type:'start'})}><Icon name="play" size={19}/>대화 시작</button><button className="secondary" disabled={disabled||!s.active||s.stopping||micClosed} onClick={()=>send({type:'end'})}><Icon name="end" size={18}/>{s.stopping||closing?'종료 중':'대화 종료'}</button></div>
          <p className="action-note">{voice.cloned&&s.tts_status==='연결 안 됨'?'음성 서버 연결 실패 · 서버와 연결 설정 확인 필요':s.diagnostic?'대화 시작 시 마이크·실제 음성 API 사용':'대화 시작 또는 자동 알림 시 마이크·실제 음성 API 사용'}</p>
          {conversation.live&&<p className="action-note">Live STOP은 대화를 종료합니다.</p>}
          <ResponseLatency value={s.response_latency} connected={connected}/>
          <details className="transcript-panel" open><summary>대화 전사 <span>{s.transcripts.length}개</span></summary><div className="transcripts" ref={scroll}>{s.transcripts.length?s.transcripts.map(t=><div className={`turn ${t.role}`} key={t.id}><span>{t.role==='user'?'나':'MindMate'}{t.interrupted?' · 중단':''}</span><p>{t.interrupted?'응답 중단':t.text}</p></div>):<p className="empty-copy">전사 없음</p>}</div><p className="transcript-note">전사와 실제 재생 길이는 다를 수 있음 · 새 대화 시작 시 초기화</p></details>
        </article>
      </section><aside className="inspector" aria-label="상태와 시험 기록">
        <article className="card mode-card"><div className="section-title"><h2>동작 모드</h2><span className="auto">{s.diagnostic?(s.active?'대화 중 자동 전환':'시험 모드 선택'):'자동 전환'}</span></div><div className="mode-route"><div className={!hand?'selected':''}><Icon name="eye"/><strong>상황 판단</strong><small>{s.diagnostic?'사진 분석 시험':'대화 대기'}</small></div><span className="route-arrow"><Icon name="arrow" size={17}/></span><div className={hand?'selected':''}><Icon name="hand"/><strong>손바닥 감지</strong><small>{s.diagnostic?'인식 시험 · 대화 중 STOP':'대화 연결·진행'}</small></div></div></article>
        <article className="card settings"><div className="section-title"><h2>연결 설정</h2><button className="text-button" disabled={settingDisabled||conversationUnavailable} onClick={()=>send({type:'check'})}>{s.checking?'확인 중…':'연결 확인'}</button></div><div className="service-row"><span>계정 인증</span><b>{s.account_status||'확인 전'}</b></div><div className="service-row"><span>개인 음성 서버</span><b>{voice.known&&!voice.cloned?'현재 음성에서 미사용':s.tts_status||'확인 전'}</b></div>
          <ConversationMode s={s} send={send} disabled={disabled||voiceWork||voicePending!==null} commandError={error} pending={conversationPending} setPending={setConversationPending}/>
          <ConversationVoice s={s} send={send} disabled={disabled||conversationUnavailable||conversationPending!==null||libraryBusy}
            busy={promptBusy} commandError={error} pending={voicePending} setPending={setVoicePending} onPromptBusy={setPromptBusy} onPromptReady={setPromptReady}/>
          <VoiceModelSelect s={scopedVoice} send={send} disabled={voiceSettingsDisabled} profile={voice.profile}/>
          <VoiceLibrary key={s.conversation_mode} s={scopedVoice} mode={s.conversation_mode} disabled={disabled||s.active||s.stopping||s.checking||s.manual_start_pending||s.prompt_voice_busy||['connecting','closing','saving'].includes(s.mode)||promptBusy||voiceWaiting||conversationUnavailable||!voice.cloned}
            onBusyChange={setLibraryBusy}/>
          <details className="device-options"><summary>마이크 · 스피커 선택</summary>{[['input_device','input','마이크'],['output_device','output','스피커']].map(([field,channel,label])=><label key={field}>{label}<select aria-label={label} disabled={settingDisabled} value={s[field]??''} onChange={e=>option({[field]:e.target.value===''?null:Number(e.target.value)})}><option value="">Windows 기본 장치</option>{s.devices.filter(d=>d[channel]).map(d=><option value={d.id} key={d.id}>{d.name}</option>)}</select></label>)}<small>{s.device_error||(!s.devices_loaded?'연결 확인 후 장치 목록 표시':'선택 장치를 음성 입출력에 사용')}</small></details>
          <label className="check-label"><input type="checkbox" checked={s.save_raw||false} disabled={settingDisabled} onChange={e=>option({save_raw:e.target.checked})}/><span>대화 저장<small>선택 시 대화 종료 후 본인 계정에 원문 저장 · 일정 먼저 처리 · 일반 기억은 5회마다 정리<br/>학습·요리 구분 없이 공통 기억 사용<br/>전송 대기 원문은 이 기기의 재전송 대기함에 보관</small></span></label>
          <MemorySave value={s.memory_save} connected={connected}/>
        </article>
        <article className="card measurements"><div className="section-title"><h2>응답 시간</h2><span className="auto">실측</span></div><div className="metrics"><div><span>대화 준비</span><strong>{ms('session_ready_ms')}</strong></div><div><span>첫 음성 버퍼</span><strong>{ms('first_audio_queue_ms')}</strong></div><div><span>STOP → 버퍼 제거</span><strong>{ms('stop_clear_ms')}</strong></div></div><details><summary>구간별 보기</summary><dl><dt>기억 조회</dt><dd>{ms('memory_ms')}</dd><dt>{conversation.live?'Live 연결':'Realtime 연결'}</dt><dd>{conversation.live?ms('live_connect_ms'):ms('realtime_connect_ms')}</dd><dt>합성 첫 조각</dt><dd>{voice.cloned?ms('tts_first_chunk_ms'):'—'}</dd><dt>VLM 모델 추론</dt><dd>{Number.isFinite(s.analysis_result?.generation_s)&&s.analysis_result.generation_s>=0?`${s.analysis_result.generation_s.toFixed(1)} s`:s.analyzing?'분석 중':'미측정'}</dd></dl></details><p>버퍼 기준 측정 · 실제 스피커 지연과 다를 수 있음</p></article>
      </aside></div>
      <section className="card log-card"><div className="section-title"><h2>시험 기록 <span>{s.logs.length}</span></h2><div><button className="text-button" onClick={exportLogs} disabled={!s.logs.length}>기록 내보내기</button><button className="text-button muted" disabled={disabled} onClick={()=>send({type:'clear_logs'})}>비우기</button></div></div><div className="log-list" aria-label="시험 이벤트">{s.logs.length?[...s.logs].reverse().map(log=><div className="log-row" key={log.id}><time>{time(log.at)}</time><span className="log-kind">{log.kind}</span><span>{log.message}</span></div>):<p className="empty-copy">기록 없음</p>}</div><p className="log-note">최근 100개 상태 기록 · 내보내기에서 대화 원문·키 제외</p></section>

    </main>
  </div>;
}
createRoot(document.getElementById('root')).render(<App/>);
