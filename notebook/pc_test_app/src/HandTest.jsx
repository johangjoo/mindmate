import React, {useEffect, useRef, useState} from 'react';

const BONES=[[0,1],[1,2],[2,3],[3,4],[0,5],[5,6],[6,7],[7,8],[5,9],[9,10],[10,11],[11,12],[9,13],[13,14],[14,15],[15,16],[13,17],[0,17],[17,18],[18,19],[19,20]];
const FRESH_MS=2000;
const finite=value=>typeof value==='number'&&Number.isFinite(value);
function validFrame(value,epoch) {
  const d=value?.hand_diagnostics;
  return !!(value&&typeof value.jpeg==='string'&&value.jpeg.length>0&&value.jpeg.length<4000000
    &&finite(value.captured_at)&&finite(value.timestamp)&&d&&d.mode_id===epoch
    &&Number.isInteger(d.width)&&d.width>0&&d.width<=8192&&Number.isInteger(d.height)&&d.height>0&&d.height<=8192
    &&Array.isArray(d.landmarks)&&[0,21].includes(d.landmarks.length)
    &&d.landmarks.every(p=>p&&finite(p.x)&&finite(p.y)&&finite(p.z))
    &&typeof d.candidate==='boolean'&&typeof d.latched==='boolean'
    &&finite(d.hold_s)&&d.hold_s>=0&&finite(d.hold_target_s)&&d.hold_target_s>0
    &&Number.isInteger(d.stop_count)&&d.stop_count>=0&&typeof d.reason==='string'
    &&(value.age_s===undefined||(finite(value.age_s)&&value.age_s>=0&&value.age_s<FRESH_MS/1000)));
}

export default function HandTest({s,send,disabled,commandError}) {
  const [frame,setFrame]=useState(null),[previewState,setPreviewState]=useState('waiting'),[resetPending,setResetPending]=useState(false);
  const resetEpoch=useRef(null),epoch=s.camera_hand_epoch;
  const real=s.camera_source==='real';
  const ready=real&&s.camera_hand_ack===true&&s.camera_hand_enabled&&!['error','stale','off','starting'].includes(s.camera_status);
  const eligible=!disabled&&ready&&Number.isInteger(epoch)&&!resetPending;
  useEffect(()=>{if(resetPending&&(disabled||commandError||epoch!==resetEpoch.current))setResetPending(false);},[resetPending,disabled,commandError,epoch]);
  useEffect(()=>{
    let alive=true,controller=null,nextTimer=null,expiryTimer=null,lastCapture=null,lastExpiry=0;
    setFrame(null);setPreviewState('waiting');
    if(!eligible)return;
    const clear=(state='waiting')=>{if(alive){setFrame(null);setPreviewState(state);}clearTimeout(expiryTimer);};
    const poll=async()=>{
      controller=new AbortController();
      const started=performance.now();
      const timeout=setTimeout(()=>{controller?.abort();clear('stale');},FRESH_MS);
      try {
        const response=await fetch('/api/hand-preview',{signal:controller.signal,cache:'no-store'});
        if(!alive)return;
        if(response.status===204){clear();return;}
        if(!response.ok)throw new Error('preview unavailable');
        const payload=await response.json();
        if(!alive)return;
        if(!validFrame(payload,epoch)||payload.captured_at<lastCapture){clear('waiting');return;}
        // Server age and this browser's request duration are durations, not clocks
        // from different processes. Repeated captures never renew stale imagery.
        const now=performance.now();
        let expires=started+FRESH_MS-(payload.age_s||0)*1000;
        if(payload.captured_at===lastCapture)expires=Math.min(expires,lastExpiry);
        if(expires<=now){clear('stale');return;}
        const src='data:image/jpeg;base64,'+payload.jpeg;
        const image=new Image();image.src=src;
        await image.decode();
        if(!alive||controller.signal.aborted)return;
        if(performance.now()>=expires){clear('stale');return;}
        lastCapture=payload.captured_at;lastExpiry=expires;
        // The image and all landmarks are committed together from one payload.
        setFrame({...payload,src});setPreviewState('ready');
        clearTimeout(expiryTimer);
        expiryTimer=setTimeout(()=>clear('stale'),Math.max(0,expires-performance.now()));
      } catch {
        if(alive)clear(controller.signal.aborted?'stale':'error');
      } finally {
        clearTimeout(timeout);
        if(alive)nextTimer=setTimeout(poll,200);
      }
    };
    poll();
    return()=>{alive=false;controller?.abort();clearTimeout(nextTimer);clearTimeout(expiryTimer);};
  },[eligible,epoch,s.active]);
  // Hide the old epoch immediately, before an effect cleanup or pending fetch.
  const shown=eligible&&frame?.hand_diagnostics.mode_id===epoch?frame:null;
  const d=shown?.hand_diagnostics;
  const handStatus=disabled?'손 감지 상태 확인 불가 · 프로그램 연결 끊김'
    :!real?'카메라 꺼짐'
    :s.camera_status==='error'?'손 감지 연결 실패'+(s.active?' · STOP 버튼 사용':'')
    :s.camera_status==='stale'?'손 감지 신호 지연'+(s.active?' · STOP 버튼 사용':'')
    :!ready?'손바닥 감지 준비 중':'감지 준비됨';
  const detection=!d?(previewState==='error'?'영상 수신 실패':previewState==='stale'?'영상 지연 · 표시 초기화':'손 영상 대기')
    :d.latched?'STOP 감지':d.candidate?'손바닥 유지 중':d.landmarks.length?'손 감지 · STOP 조건 미충족':'손 없음';
  const hold=d?Math.min(d.hold_s,d.hold_target_s):0;
  return <section className="hand-test" aria-label="손바닥 인식 시험">
    <div className="hand-preview" data-testid="hand-preview">
      {shown?<svg key={shown.captured_at} viewBox={`0 0 ${d.width} ${d.height}`} role="img" aria-label="손바닥 카메라와 손 관절" data-testid="hand-frame">
        <image href={shown.src} x="0" y="0" width={d.width} height={d.height}/>
        {d.landmarks.length===21&&<g className={d.candidate||d.latched?'hand-landmarks accepted':'hand-landmarks'} data-testid="hand-landmarks">
          {BONES.map(([a,b])=><line key={a+'-'+b} x1={d.landmarks[a].x*d.width} y1={d.landmarks[a].y*d.height} x2={d.landmarks[b].x*d.width} y2={d.landmarks[b].y*d.height}/>)}
          {d.landmarks.map((p,i)=><circle key={i} cx={p.x*d.width} cy={p.y*d.height} r={Math.max(2,d.width/160)}/>)}
        </g>}
      </svg>:<span>{!real?'카메라를 켜 주세요.':disabled?'프로그램 연결 확인 필요':!ready?handStatus:detection}</span>}
    </div>
    <p className="hand-status" role="status">{handStatus}</p>
    <p className="hand-detection" data-testid="hand-detection" role="status">{detection}</p>
    {d?.reason&&<p className="hand-reason" data-testid="hand-reason">{d.reason}</p>}
    <p className="subtle" data-testid="hand-hold-policy">손바닥 1초 유지 · 엄지 제외</p>
    <div className="hand-hold"><label htmlFor="hand-hold-progress">유지 시간 <strong data-testid="hand-hold-time">{d?`${hold.toFixed(1)} / ${d.hold_target_s.toFixed(1)}초`:'—'}</strong></label>
      <progress id="hand-hold-progress" max={d?.hold_target_s||1} value={hold}/>
    </div>
    <div className="hand-count-row"><span>STOP 횟수 <strong data-testid="hand-stop-count">{d?d.stop_count:'—'}</strong></span>
      {!s.active&&<button className="secondary" disabled={!eligible||resetPending} onClick={()=>{resetEpoch.current=epoch;setResetPending(true);setFrame(null);send({type:'reset_hand_test'});}}>횟수 초기화</button>}
    </div>
    {d?.latched&&<p className="hand-release" data-testid="hand-release">손을 내린 뒤 다시 보여 주세요.</p>}
    <p className="analysis-note">{s.active?'대화 중 손바닥 STOP':'음성 연결 없이 손 인식만 시험'} · 영상·관절은 이 PC에서 처리, 파일 저장 안 함</p>
  </section>;
}
