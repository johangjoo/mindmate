import React from 'react';
import './response-latency.css';

const MODELS={'cosyvoice':'CosyVoice','qwen-0.6b':'Qwen 0.6B Base','qwen-1.7b':'Qwen 1.7B Base'};
const STATES={speaking:'발화 중',waiting:'출력 대기',cancelled:'중단 · 미측정',
  superseded:'새 발화 · 미측정',ended:'대화 종료 · 미측정',error:'오류 · 미측정',
  no_audio:'유효 음성 없음',ignored:'응답 제외 · 미측정',unavailable:'종료 기준 없음 · 미측정'};
const label=row=>`${row.mode==='realtime_audio'?'Realtime 직접':'개인 음성'} · ${MODELS[row.model]||row.model||'모델 미확정'}`;
const measured=row=>row?.status==='measured'&&Number.isFinite(row.seconds)&&row.seconds>=0;

export default function ResponseLatency({value,connected}) {
  const current=value?.current;
  const recent=(value?.recent||[]).filter(measured).slice(0,5);
  let status=measured(current)?`${current.seconds.toFixed(2)}초`:STATES[current?.status]||'미측정';
  if(current?.status==='waiting'&&Number.isFinite(current.waiting_s))status+=` · ${current.waiting_s.toFixed(1)}초`;
  return <section className="response-latency" data-testid="response-latency" aria-label="응답 시작 시간">
    <div className="latency-heading"><h3>응답 시작 시간</h3><span>종료 감지 → 출력</span></div>
    <div className="latency-current" role="status"><strong>{connected?status:'연결 끊김 · 마지막 표시'}</strong>
      {current&&<span>발화 {current.turn} · {label(current)}</span>}</div>
    <p>발화 종료 이벤트 수신 → 첫 무음이 아닌 PCM의 출력 장치 콜백 전달. VAD 감지·이벤트 수신 전 지연, 장치 버퍼·실제 소리 도달 시간 제외.</p>
    {recent.length>0&&<details><summary>최근 측정 {recent.length}건</summary><ol>{recent.map(row=><li key={row.turn}>
      <span>발화 {row.turn} · {label(row)}</span><strong>{row.seconds.toFixed(2)}초</strong></li>)}</ol></details>}
    <small>최근 5건 · 새 대화 시작 시 초기화 · 파일 저장 없음</small>
  </section>;
}
