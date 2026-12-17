import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';
import StopCamera from './StopCamera.jsx';
import SaveStatus from './SaveStatus.jsx';

const LANGUAGES = {ko:'한국어',ja:'일본어',en:'영어',zh:'중국어',auto:'자동'};
const MODES = {idle:'대기 중',connecting:'연결 중',listening:'듣는 중',thinking:'응답 준비 중',speaking:'말하는 중',saving:'대화 저장·처리 중',error:'연결 확인 필요'};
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
function App() {
  const [s,setState]=useState(EMPTY),[connected,setConnected]=useState(false),[error,setError]=useState('');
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
  const disabled=!connected, hand=s.camera_mode==='hand';
  const canStop=connected&&s.active&&!s.stopping&&['listening','thinking','speaking'].includes(s.mode);
  const settingDisabled=disabled||s.active||s.checking;
  const ms=key=>s.metrics[key]===undefined?'—':s.metrics[key]>=1000?`${(s.metrics[key]/1000).toFixed(2)} s`:`${s.metrics[key]} ms`;
  const time=at=>new Date(at).toLocaleTimeString('en-GB',{hour12:false,timeZone:'Asia/Seoul'});
  const exportLogs=()=>{
    const blob=new Blob([JSON.stringify({exported_at:new Date().toISOString(),simulation:true,metrics:s.metrics,events:s.logs},null,2)],{type:'application/json'});
    const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='mindmate-test-log.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  return <div className="shell">
    <header className="topbar"><a className="brand" href="/" aria-label="MindMate 홈"><span className="brandmark">m<span>·</span></span>MindMate</a><span className={`connection ${connected?'online':''}`} role="status"><i/>{connected?'프로그램 연결됨':'다시 연결 중'}</span></header>
    <main>
      <div className="hero compact-hero"><div><h1>PC 테스트</h1></div><div className="account"><div><strong>{s.account || '미연결'}</strong><span>계정</span></div></div></div>
      {(!connected||error||s.config_error||s.notice)&&<div className="notice" role="alert">{!connected?'프로그램 연결 끊김 · 재연결 전 조작 불가':error||s.config_error||s.notice}</div>}
      <div className="workspace"><section className="controls" aria-label="시험 조작">
        <StopCamera s={s} send={send} disabled={disabled}/>
        <div className="sensor-grid">
          <article className="card sensor-card"><div className="card-head"><h2>PIR 입력</h2><span className="pill">모의</span></div><div className={`sensor-symbol ${s.pir?'on':''}`}><Icon name="motion" size={32}/></div><div className="toggle-row"><div><strong>{s.pir?'있음':'없음'}</strong></div><button className={`switch ${s.pir?'on':''}`} role="switch" aria-label="PIR 있음" aria-checked={s.pir} disabled={disabled} onClick={()=>send({type:'pir',present:!s.pir})}><span/></button></div><div className="footnote">모의 입력 · 실제 센서 지연·감도 미적용</div></article>
          <article className={`card sensor-card camera ${hand?'hand-mode':''}`}><div className="card-head"><h2>{hand?'손바닥 감지':'상황 판단'}</h2><span className="pill">모의</span></div>
            {hand?<div className="hand-content"><button className="stop-button" disabled={!canStop} onClick={()=>send({type:'stop'})}><Icon name="hand" size={28}/><span>손바닥 STOP<small>답변만 멈추고 계속 듣기</small></span></button><span className="subtle">대화 종료 시 상황 판단으로 전환</span></div>:<><div className="scene-buttons" role="group" aria-label="모의 카메라 상황"><button aria-pressed={s.scene==='rest'} disabled={disabled} onClick={()=>send({type:'scene',scene:'rest'})}><Icon name="coffee" size={26}/>노는 중<small>휴식 · 휴대폰</small></button><button aria-pressed={s.scene==='study'} disabled={disabled} onClick={()=>send({type:'scene',scene:'study'})}><Icon name="book" size={26}/>공부 중<small>독서 · 필기 · PC</small></button></div><div className="footnote">자동 알림 시험용 · 카메라 분석과 별개</div></>}
          </article>
        </div>
        <div className={`decision ${s.sensor_pass?'pass':''}`}><span className="decision-icon"><Icon name={s.sensor_pass?'check':'eye'} size={19}/></span><div><strong>{s.decision||'PIR 없음 · 보류'}</strong><span>자동 알림 조건: 허용시간 · PIR 있음 · 휴식 · 알릴 Task</span></div></div>
        <article className="card reminder-card"><div className="section-title"><h2>Task 알림 시험</h2><label className="check-label"><input type="checkbox" checked={s.reminder_enabled||false} disabled={disabled||s.task_status!=='connected'} onChange={e=>send({type:'reminders',enabled:e.target.checked})}/>자동 알림</label></div>
          <p className="subtle">서버 기준 {s.server_time?time(s.server_time):'확인 중'} · 모바일 수신 확인: 앱 실행 필요</p>
          {(s.tasks||[]).length?(s.tasks||[]).map(t=><div className="task-preview" key={t.task_id}><strong>{t.title}</strong><p>{t.due_date}까지{t.reminder_not_before?` · ${time(t.reminder_not_before)}부터 알림`:''}</p>{t.delete_after_delivery&&<small>시험용 · PC 재생 완료 + 앱 표시 확인 후 Task 삭제</small>}</div>):<p className="empty-copy">기한이 남은 할 일 없음</p>}
          <h3>전달 기록</h3>{!(s.deliveries||[]).length&&<p className="empty-copy">전달 기록 없음</p>}
          {(s.deliveries||[]).map(d=><div className="task-preview" role="status" key={d.delivery_id}><strong>{d.title}</strong><p>{d.task_deleted_at?'양쪽 전달 완료 · Task 삭제 확인':d.status==='completed'?(d.mobile_received_at?'PC·앱 전달 완료':'PC 재생 완료 · 앱 표시 대기'):d.status==='playing'?'알림 재생 중':d.status==='preparing'?'알림 준비 중':`재생 중단 또는 미완료 (${d.status}) · Task 유지`}</p><small>{time(d.occurred_at)} · {d.mobile_received_at?'앱 표시 확인됨':'앱 표시 대기'}</small></div>)}
        </article>
        <article className="card conversation"><div className="card-head"><h2>음성 대화</h2><span className="live-tag">실제 음성</span></div>
          <div className="voice-stage"><div className={`voice-orb ${s.active?'active':''} ${s.mode}`}><Icon name="mic" size={35}/><div className="waves"><b/><b/><b/><b/><b/></div></div><div className="voice-copy"><h3>{connected?MODES[s.mode]||s.mode:'연결 대기'}</h3><p>{s.mode==='saving'?'마이크 종료 · 저장·처리 중':s.active?'PC 마이크 사용 중':'대화 시작 시 마이크 활성화'}</p>{s.active&&<span className="elapsed">{Math.floor(s.session_elapsed_s/60)}:{String(s.session_elapsed_s%60).padStart(2,'0')} · {s.output==='cosyvoice_tts'?'서버 TTS':'Realtime 음성'}</span>}</div></div>
          <div className="conversation-actions"><button className="primary" disabled={disabled||s.active||!s.config_ready||s.checking} onClick={()=>send({type:'start'})}><Icon name="play" size={19}/>대화 시작</button><button className="secondary" disabled={disabled||!s.active||s.stopping} onClick={()=>send({type:'end'})}><Icon name="end" size={18}/>{s.stopping?'종료하는 중':'대화 종료'}</button></div>
          <p className="action-note">{s.output==='cosyvoice_tts'&&s.tts_status==='연결 안 됨'?'서버 TTS 연결 실패 · 서버와 연결 설정 확인 필요':'대화·자동 알림 시작 시 마이크와 음성 API 사용'}</p>
          <details className="transcript-panel" open><summary>대화 전사 <span>{s.transcripts.length}개</span></summary><div className="transcripts" ref={scroll}>{s.transcripts.length?s.transcripts.map(t=><div className={`turn ${t.role}`} key={t.id}><span>{t.role==='user'?'나':'MindMate'}{t.interrupted?' · 중단':''}</span><p>{t.interrupted?'중단된 답변':t.text}</p></div>):<p className="empty-copy">대화 전사 없음</p>}</div><p className="transcript-note">생성·인식된 문장 · 실제 재생 범위와 다를 수 있음 · 새 대화 시 초기화</p></details>
        </article>
      </section><aside className="inspector" aria-label="상태와 시험 기록">
        <article className="card mode-card"><div className="section-title"><h2>동작 모드</h2><span className="auto">자동 전환</span></div><div className="mode-route"><div className={!hand?'selected':''}><Icon name="eye"/><strong>상황 판단</strong><small>대화 대기</small></div><span className="route-arrow"><Icon name="arrow" size={17}/></span><div className={hand?'selected':''}><Icon name="hand"/><strong>손바닥 감지</strong><small>대화 연결·진행</small></div></div><p>대화 중: 상황 판단 중지 · STOP 입력 활성</p></article>
        <article className="card settings"><div className="section-title"><h2>연결 설정</h2><button className="text-button" disabled={disabled||s.active||s.checking} onClick={()=>send({type:'check'})}>{s.checking?'확인 중…':'연결 확인'}</button></div><div className="service-row"><span>계정 인증</span><b>{s.account_status||'확인 전'}</b></div><div className="service-row"><span>서버 TTS</span><b>{s.tts_status||'확인 전'}</b></div><label>답변 언어<select aria-label="답변 언어" disabled={!connected || !s.language_ready || !Number.isSafeInteger(s.language_version)} value={s.response_language || 'ko'} onChange={e=>send({type:'set_response_language',language:e.target.value,version:s.language_version})}>
            {Object.entries(LANGUAGES).map(([key,label])=><option key={key} value={key}>{label}</option>)}
          </select></label>
          {s.language_notice ? <p role="status">{s.language_notice}</p> : s.active_language && s.active_language!==s.response_language && <p role="status">현재 대화 · {LANGUAGES[s.active_language]}</p>}
          <label>음성 출력<select aria-label="음성 출력" disabled={settingDisabled} value={s.output||'cosyvoice_tts'} onChange={e=>option({output:e.target.value})}><option value="cosyvoice_tts">서버 TTS</option><option value="realtime_audio">Realtime 기본 음성</option></select></label><label>캐릭터<select aria-label="캐릭터" disabled={settingDisabled} value={s.character||'study'} onChange={e=>option({character:e.target.value})}><option value="study">공부 친구</option><option value="cooking">요리 친구</option></select></label>
          <details className="device-options"><summary>마이크 · 스피커 선택</summary>{[['input_device','input','마이크'],['output_device','output','스피커']].map(([field,channel,label])=><label key={field}>{label}<select aria-label={label} disabled={settingDisabled} value={s[field]??''} onChange={e=>option({[field]:e.target.value===''?null:Number(e.target.value)})}><option value="">Windows 기본 장치</option>{s.devices.filter(d=>d[channel]).map(d=><option value={d.id} key={d.id}>{d.name}</option>)}</select></label>)}<small>{s.device_error||(!s.devices_loaded?'장치 목록: 연결 확인 필요':'선택한 장치 적용')}</small></details>
          <label className="check-label"><input type="checkbox" checked={s.save_raw||false} disabled={settingDisabled} onChange={e=>option({save_raw:e.target.checked})}/><span>대화 저장<small>기본 꺼짐 · 종료 후 원문 저장·일정 반영<br/>일반 기억은 5회마다 정리</small></span></label>
          <SaveStatus value={s.conversation_save}/>
        </article>
        <article className="card measurements"><div className="section-title"><h2>응답 시간</h2><span className="auto">실측</span></div><div className="metrics"><div><span>대화 준비</span><strong>{ms('session_ready_ms')}</strong></div><div><span>첫 음성 버퍼</span><strong>{ms('first_audio_queue_ms')}</strong></div><div><span>STOP → 버퍼 제거</span><strong>{ms('stop_clear_ms')}</strong></div></div><details><summary>구간별 보기</summary><dl><dt>기억 조회</dt><dd>{ms('memory_ms')}</dd><dt>Realtime 연결</dt><dd>{ms('realtime_connect_ms')}</dd><dt>합성 첫 조각</dt><dd>{ms('tts_first_chunk_ms')}</dd><dt>VLM 추론</dt><dd>{s.scene_trial?.result?.generation_s!=null?`${s.scene_trial.result.generation_s.toFixed(2)} s`:'—'}</dd></dl></details><p>오디오 버퍼 기준 · 실제 스피커 지연과 차이 가능</p></article>
      </aside></div>
      <section className="card log-card"><div className="section-title"><h2>시험 기록 <span>{s.logs.length}</span></h2><div><button className="text-button" onClick={exportLogs} disabled={!s.logs.length}>기록 내보내기</button><button className="text-button muted" disabled={disabled} onClick={()=>send({type:'clear_logs'})}>비우기</button></div></div><div className="log-list" aria-label="시험 이벤트">{s.logs.length?[...s.logs].reverse().map(log=><div className="log-row" key={log.id}><time>{time(log.at)}</time><span className="log-kind">{log.kind}</span><span>{log.message}</span></div>):<p className="empty-copy">상태 기록 없음</p>}</div><p className="log-note">최근 100개 · 내보내기에서 대화 원문·키 제외</p></section>

    </main>
  </div>;
}
createRoot(document.getElementById('root')).render(<App/>);
