import React,{useState} from 'react';

const choices = [
  ['frequent','자주',0.55],['occasional','가끔',0.70],['when_needed','필요할 때만',0.85]
];
const attention={CASUAL:'여가·휴식',FOCUSED:'집중 중',UNKNOWN:'활동 식별 불가'};
const seconds=value=>Number.isFinite(value)?value.toFixed(2)+'초':'—';

export default function SceneTrial({state={},send,disabled,connected}) {
  const [frequency,select]=useState('occasional');
  const {phase,count,collection_s,roundtrip_s,result}=state;
  const busy=phase==='collecting'||phase==='analyzing';
  const verdict=result?.levels[frequency];
  return <section className="scene-trial" aria-label="YSI V3.5 행동 분석">
    <div className="section-title">
      <h2>행동 분석 · YSI V3.5</h2>
      <span className="pill">수동 시험</span>
    </div>
    <div className="trial-levels" role="group" aria-label="말 걸기 빈도">
      {choices.map(([key,label,min])=><button key={key} type="button" aria-pressed={frequency===key}
          onClick={()=>select(key)}>
        {label}<small>{(result?.levels[key].threshold??min).toFixed(2)} 이상</small>
      </button>)}
    </div>
    <p className="trial-note">0초 · 5초 · 10초 사진 3장 서버 전송 · 자동 알림과 별개</p>
    <div className="trial-control">
      {busy?<button className="secondary" disabled={!connected} onClick={()=>send({type:'scene_cancel'})}>분석 취소</button>
        :<button className="primary" disabled={disabled||phase==='draining'} onClick={()=>send({type:'scene_trial'})}>테스트 1회</button>}
      <div>{phase==='collecting'?<>사진 {count}/3 · {collection_s.toFixed(1)}/10초</>
        :phase==='analyzing'?<>사진 3/3 · 분석 중 {roundtrip_s.toFixed(1)}초</>
        :phase==='draining'?'이전 요청 종료 대기':phase==='done'?'사진 3/3 · 분석 완료'
        :phase==='error'?<span role="alert">{state.message}</span>
        :disabled?'카메라·연결 확인 필요':'사진 0/3'}</div>
    </div>
    {result&&<div className="trial-result" role="status">
      <div>{attention[result.attention]} · {result.now}</div>
      <strong>{verdict.allowed?'말 걸기 가능':'말 걸기 불가'} · {result.score}점</strong>
      {verdict.reason&&<div>{verdict.reason}</div>}
      <p>사진 수집 {seconds(collection_s)} · 수집 후 응답 {seconds(roundtrip_s)} · 추론 {seconds(result.generation_s)}</p>
    </div>}
  </section>;
}
