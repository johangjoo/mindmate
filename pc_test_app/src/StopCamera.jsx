import React,{useEffect,useState} from 'react';
import SceneTrial from './SceneTrial.jsx';

const states={off:'감지 꺼짐',starting:'감지 준비 중',ready:'감지 준비됨',hand:'손 감지',
  open:'손바닥 · 1초 유지',stop:'STOP',error:'감지 오류',stale:'영상 대기'};

export default function StopCamera({s,send,disabled}) {
  const [index,setIndex]=useState(s.camera_index??0),[url,setUrl]=useState(null);
  const real=s.camera_source==='real';
  useEffect(()=>setIndex(s.camera_index??0),[s.camera_index]);
  useEffect(()=>{
    if(!real||disabled){setUrl(null);return;}
    let alive=true,timer,objectUrl;
    const controller=new AbortController();
    const poll=async()=>{
      try {
        const response=await fetch('/api/camera.jpg',{cache:'no-store',signal:controller.signal});
        if(response.status===200&&response.headers.get('content-type')?.startsWith('image/jpeg')) {
          const blob=await response.blob();
          if(alive){const next=URL.createObjectURL(blob);if(objectUrl)URL.revokeObjectURL(objectUrl);objectUrl=next;setUrl(next);}
        } else if(alive) setUrl(null);
      } catch {if(alive)setUrl(null);}
      if(alive)timer=setTimeout(poll,500);
    };
    poll();return()=>{alive=false;clearTimeout(timer);controller.abort();if(objectUrl)URL.revokeObjectURL(objectUrl);};
  },[real,disabled]);
  const locked=disabled||s.active||s.camera_changing;
  return <article className="card stop-camera" aria-label="카메라">
    <div className="section-title"><h2>카메라</h2><span className="pill">{real?'실제 카메라':'꺼짐'}</span></div>
    <div className="stop-camera-controls"><label htmlFor="stop-camera-index">카메라 번호</label>
      <input id="stop-camera-index" type="number" min="0" max="9" step="1" value={index} disabled={locked||real} onChange={e=>setIndex(e.target.value)}/>
      <button className="secondary" disabled={locked||!Number.isInteger(Number(index))||Number(index)<0||Number(index)>9}
        onClick={()=>send({type:'camera',source:real?'simulated':'real',index:Number(index)})}>
        {s.camera_changing?'전환 중':real?'카메라 끄기':'카메라 켜기'}</button>
    </div>
    {real&&<div className="stop-camera-preview">{url?<img src={url} alt="카메라 미리보기"/>:<p>영상 대기</p>}</div>}
    {s.camera_error?<p className="notice" role="alert">{s.camera_error}</p>:real&&<p role="status">{s.active?(states[s.gesture_state]||'감지 상태 확인 중'):'대화 대기 · 손 감지 꺼짐'}</p>}
    <p className="footnote">대화 중 STOP · 손바닥 1초 유지 · 엄지 제외 · 네 손가락 펴기</p>
    {!s.active&&<SceneTrial state={s.scene_trial} send={send}
      disabled={locked||!real||!s.camera_preview||!!s.camera_error||!s.config_ready} connected={!disabled}/>}
  </article>;
}
