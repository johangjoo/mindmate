import React from 'react';

const seconds=value=>Number.isFinite(value)&&value>=0?value.toFixed(1):null;

export default function SceneAnalysis({s,send,disabled}) {
  const phase=s.analysis_phase||'off',r=s.analysis_result,c=s.analysis_collection;
  const known=!disabled&&s.analysis_schema===2&&c&&Number.isInteger(c.count)&&c.count>=0&&c.count<=3;
  const count=known?c.count:null;
  const elapsed=known&&phase==='server'?seconds(s.analysis_elapsed_s):null;
  const duration=seconds(s.analysis_duration_s);
  const error=!!s.analysis_error||phase==='camera_error'||phase==='backoff';
  const retrying=s.analysis_auto&&!s.active&&!['paused','conversation','off','draining','unconfigured'].includes(phase);
  const states={off:'카메라 꺼짐',collecting:'사진 수집 중',server:'분석 중',
    conversation:'대화 중 · 분석 중지',draining:'이전 요청 종료 대기',
    paused:'일시정지',cooldown:'분석 준비 중',backoff:'분석 실패 · 재시도 대기',
    camera_error:'카메라 연결 확인 필요',unconfigured:'연결 설정 확인 필요',ready:'분석 준비 중'};
  const status=disabled?'연결 끊김':s.analysis_schema!==2?'업데이트 적용 대기'
    :elapsed!==null?'분석 중 · '+elapsed+'초':states[phase]||'상태 확인 중';
  const result=known&&!error&&r&&typeof r.allowed==='boolean'&&typeof r.now==='string'?r:null;
  return <section className="analysis-panel photo-analysis" aria-label="사진 분석">
    <div className="photo-collection" data-testid="photo-collection">
      <div className="photo-heading"><h3>사진 수집</h3><strong data-testid="photo-count">{count===null?'확인 중':count+'/3'}</strong></div>
      <div className="photo-slots" aria-label="사진 선택 간격">
        {[0,5,10].map((seconds,i)=><span key={seconds} className={count!==null&&i<count?'captured':''}>{seconds}초</span>)}
      </div>
      <p className="analysis-note">5초 간격 · 3장 수집 후 한 번 분석</p>
    </div>
    <p className="photo-status" data-testid="analysis-status" role="status">{status}</p>
    {error&&<p className="notice" role="alert">분석 실패 · {phase==='camera_error'?'카메라 연결 확인 필요':retrying?'자동 재시도 대기':'자동 분석 일시정지'}</p>}
    {result?<div className="photo-result" data-testid="photo-result">
      <h4>사진 분석 결과</h4>
      <p className="observed-action" data-testid="observed-action">{result.now}</p>
      <div className="photo-verdict"><span>말 걸기 판단</span><strong data-testid="scene-verdict">{result.allowed?'가능':'불가'}</strong></div>
      {duration!==null&&<p className="analysis-note" data-testid="analysis-duration">분석 소요 {duration}초</p>}
    </div>:!error&&<p className="analysis-note" data-testid="result-empty">{disabled?'연결 확인 필요':'분석 결과 대기'}</p>}
    <div className="analysis-actions">
      <button className="secondary" disabled={disabled||s.camera_source!=='real'} onClick={()=>send({type:'auto_analysis',enabled:!s.analysis_auto})}>{s.analysis_auto?'자동 분석 일시정지':'자동 분석 재개'}</button>
      <button className="text-button" disabled={!known||!s.camera_can_analyze} onClick={()=>send({type:'analyze'})}>사진 다시 수집</button>
    </div>
    <p className="analysis-note">사진에 대한 판단 · 자동 알림 꺼짐<br/>이미지 3장 서버 전송 · 영상 파일 저장 안 함</p>
  </section>;
}
