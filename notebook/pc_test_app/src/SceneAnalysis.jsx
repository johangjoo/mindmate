import React, {useEffect, useState} from 'react';

const seconds=value=>Number.isFinite(value)&&value>=0?value.toFixed(1):null;
const timeText=value=>seconds(value)===null?'—':seconds(value)+'초';
const jhjVariants=['v1','v2','j','v2_legacy'];
const ysiVariants=['v3','v3_5'];
const variants=[...jhjVariants,...ysiVariants];
const variantLabels={v1:'V1',v2:'V2',j:'J',v2_legacy:'V2 이전',v3:'V3',v3_5:'V3.5'};
const serverLabels={pc:'PC 경유',notebook:'노트북 직접(진단)'};
const frequencies={frequent:'자주',occasional:'가끔',when_needed:'필요할 때만'};
const requiredCounts={frequent:1,occasional:2,when_needed:3};
const thresholds={frequent:.55,occasional:.70,when_needed:.85};
const scoreNumber=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=1;
const scoreText=value=>scoreNumber(value)?String(value):'—';
const thresholdText=value=>scoreNumber(value)?value.toFixed(2):'—';
const nullableBoolean=value=>value===null||typeof value==='boolean';
const ysiRecord=value=>value?.judgement_schema===2&&value.policy==='ysi'
  &&Object.hasOwn(frequencies,value.frequency)&&value.threshold===thresholds[value.frequency]
  &&(value.score===null||scoreNumber(value.score))&&nullableBoolean(value.effective_allowed)
  &&(value.effective_allowed===null||scoreNumber(value.score));
const policyMetadata=value=>value&&['jhj','ysi'].includes(value.policy)&&Object.hasOwn(frequencies,value.frequency)
  &&value.required===(value.policy==='ysi'?1:requiredCounts[value.frequency])
  &&Number.isInteger(value.policy_epoch)&&value.policy_epoch>=0&&Number.isInteger(value.policy_round)&&value.policy_round>=0
  &&Number.isInteger(value.streak)&&value.streak>=0&&value.streak<=(value.policy==='ysi'?1:3)
  &&typeof value.condition_met==='boolean'&&nullableBoolean(value.effective_allowed)
  &&(value.policy==='ysi'?((value.score===null||scoreNumber(value.score))&&value.threshold===thresholds[value.frequency]
    &&(value.effective_allowed===null||scoreNumber(value.score)))
    :value.score===null&&value.threshold===null);
const rawVerdicts={allowed:'가능',disallowed:'불가',unknown:'판단불가',error:'오류'};
const completedTime=value=>{
  const date=new Date(value);
  return value&&Number.isFinite(date.getTime())?date.toLocaleString('ko-KR',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}):'시각 없음';
};
const scenarios=['휴대폰 보기','독서','필기','키보드 작업','휴식','빈자리','두 사람','직접 입력'];
const errors={invalid_model_output:'응답형식오류',output_limit:'출력한도',inference_error:'추론오류',
  response_error:'응답 검증 오류',transport_error:'연결 오류',collection_error:'사진 수집 실패',
  collection_missed:'사진 수집 간격 누락',recording_error:'기록 저장 실패',
  collection_timeout:'사진 수집 시간 초과',camera_unavailable:'카메라 연결 확인 필요'};
const verdict=r=>r?.valid===true&&typeof r.allowed==='boolean'?(r.allowed?'가능':'불가')
  :r?.valid===false?(errors[r.error]||'응답 오류'):'—';
const effectiveVerdict=(row,valid,error)=>valid===false?(errors[error]||'응답 오류')
  :ysiRecord(row)&&typeof row.effective_allowed==='boolean'?(row.effective_allowed?'가능':'불가'):'판단불가';
const measurementVerdict=(row,variant)=>!row?'—':ysiVariants.includes(variant)||row.policy==='ysi'
  ?effectiveVerdict(row,row.valid,row.error):verdict(row);
const ratings=[['unrated','미평가'],['correct','맞음'],['partial','일부 맞음'],['incorrect','틀림']];
const reviewValues=run=>({accuracy:run.accuracy||'unrated',verdict_accuracy:run.verdict_accuracy||'unrated',notes:run.notes||''});
const matches=(a,b)=>a.accuracy===b.accuracy&&a.verdict_accuracy===b.verdict_accuracy&&a.notes===b.notes;

function Review({run,send,disabled,commandError,recordingError}) {
  const [draft,setDraft]=useState(()=>reviewValues(run)),[pending,setPending]=useState(false);
  const saved=reviewValues(run),dirty=!matches(draft,saved);
  useEffect(()=>{if(pending&&(!dirty||commandError||recordingError||disabled))setPending(false);},[dirty,commandError,recordingError,disabled,pending]);
  const edit=change=>setDraft(previous=>({...previous,...change}));
  return <div className="test-review" aria-label="결과 평가">
    <h4>{run.number}회차 평가</h4>
    <div className="review-ratings">
      {[['accuracy','행동 설명 정확도'],['verdict_accuracy','가능·불가 판정 정확도']].map(([field,label])=><label key={field}>{label}
        <select aria-label={label} value={draft[field]} disabled={disabled||pending} onChange={e=>edit({[field]:e.target.value})}>
          {ratings.map(([value,text])=><option key={value} value={value}>{text}</option>)}
        </select>
      </label>)}
    </div>
    <label>특이사항<textarea aria-label="특이사항" rows="2" maxLength={2000} value={draft.notes} disabled={disabled||pending} onChange={e=>edit({notes:e.target.value})}/></label>
    <div className="analysis-actions"><button className="secondary" disabled={disabled||pending||!dirty||!!recordingError}
      onClick={()=>{setPending(true);send({type:'analysis_review',run_id:run.run_id,...draft});}}>평가 저장</button>
      <span className="analysis-note" role="status">{pending?'평가 저장 중':dirty?'저장하지 않은 평가':run.saved?'파일에 저장됨':'파일 저장 대기'}</span>
    </div>
    {dirty&&<p className="analysis-note">다음 테스트 전에 평가 저장을 눌러 주세요.</p>}
  </div>;
}

export default function SceneAnalysis({s,send,disabled,commandError}) {
  const [scenario,setScenario]=useState(''),[custom,setCustom]=useState(''),[pendingRun,setPendingRun]=useState(null),[pendingTarget,setPendingTarget]=useState(null);
  const [pendingJudgement,setPendingJudgement]=useState(null);
  const [pendingVariant,setPendingVariant]=useState(null);
  const judgement=s.analysis_judgement;
  const policyKnown=judgement?.schema===2&&policyMetadata(judgement)&&Array.isArray(judgement.recent)
    &&judgement.recent.length<=3&&judgement.recent.every(row=>row&&typeof row==='object')&&typeof judgement.action_ready==='boolean';
  const isYsi=policyKnown&&judgement.policy==='ysi';
  const phase=s.analysis_phase||'off',r=s.analysis_result,c=s.analysis_collection;
  const variant=s.analysis_variant,target=variant==='v1'?1:3;
  const availableVariants=isYsi?ysiVariants:jhjVariants;
  const modeMatches=policyKnown&&availableVariants.includes(variant);
  const known=!disabled&&s.analysis_schema===5&&modeMatches&&s.analysis_frame_count===target
    &&c&&Number.isInteger(c.count)&&c.count>=0&&c.count<=target;
  const run=known?s.analysis_test:null,recording=known?s.analysis_recording:null;
  const serverTarget=s.analysis_server_target,serverKnown=Object.hasOwn(serverLabels,serverTarget)&&typeof s.analysis_local_available==='boolean';
  const running=['collecting','running'].includes(run?.status);
  const waiting=!!pendingRun||pendingTarget!==null||pendingJudgement!==null||pendingVariant!==null||running||s.analysis_draining||s.analyzing||['collecting','server','draining'].includes(phase);
  useEffect(()=>{if(pendingRun&&(s.analysis_test?.run_id!==pendingRun.before||commandError||disabled))setPendingRun(null);},[s.analysis_test?.run_id,commandError,disabled,pendingRun]);
  useEffect(()=>{if(pendingTarget!==null&&(serverTarget===pendingTarget||commandError||disabled))setPendingTarget(null);},[serverTarget,commandError,disabled,pendingTarget]);
  useEffect(()=>{if(pendingVariant!==null&&((known&&variant===pendingVariant)||commandError||disabled))setPendingVariant(null);},[known,variant,commandError,disabled,pendingVariant]);
  useEffect(()=>{if(pendingJudgement!==null&&((known&&judgement?.policy===pendingJudgement.policy&&judgement?.frequency===pendingJudgement.frequency)||commandError||disabled))setPendingJudgement(null);},[known,judgement?.policy,judgement?.frequency,commandError,disabled,pendingJudgement]);
  const action=(scenario==='직접 입력'?custom:scenario).trim();
  const count=known?c.count:null;
  const elapsed=known&&phase==='server'?seconds(s.analysis_elapsed_s):null;
  const cancelled=run?.status==='cancelled';
  const error=(!cancelled&&!!s.analysis_error)||phase==='camera_error';
  const states={off:'카메라 꺼짐',collecting:'사진 수집 중',server:'분석 중',
    conversation:'대화 중 · 분석 중지',draining:'이전 요청 종료 대기',
    paused:'테스트 대기',cooldown:'테스트 대기',backoff:'테스트 대기',
    camera_error:'카메라 연결 확인 필요',unconfigured:'연결 설정 확인 필요',ready:'테스트 대기'};
  const status=disabled?'연결 끊김':s.analysis_schema!==5||!policyKnown?'업데이트 적용 대기':!modeMatches?'측정 모드 확인 중'
    :elapsed!==null?'전체 왕복 진행 · '+elapsed+'초':states[phase]||'상태 확인 중';
  const result=known&&r&&r.variant===variant&&typeof r.valid==='boolean'
    &&(r.valid?(typeof r.allowed==='boolean'&&typeof r.now==='string'):r.allowed===null&&errors[r.error])?r:null;
  const showResult=result&&(!error||result.valid===false);
  const description={v1:'영어 · 1장 · 1회 휴식 판정 (5회 누적 제외)',v2:'YSI 영어 · 집중도 판정',j:'한국어 · 기존 J 원본',v2_legacy:'영어 · 이전 휴식 판정',v3:'YSI · 점수 판정 · 3장',v3_5:'YSI · 여가 활동을 반영한 점수 판정 · 3장'};
  const terminal=run&&['completed','error','cancelled'].includes(run.status);
  const runStatus={completed:'완료',error:'실패',cancelled:'취소',collecting:'사진 수집 중',running:'분석 중'};
  const finalJudgement=waiting?'판정 중':cancelled||!judgement?.recent?.length?'판정 대기'
    :judgement.action_ready===true&&judgement.condition_met===true?'말 걸기 가능':'말 걸기 불가';
  const resultPolicy=isYsi&&ysiRecord(run)&&run.variant===variant&&run.frequency===judgement.frequency
    &&run.policy_epoch===judgement.policy_epoch&&['completed','error'].includes(run.status)?run:null;
  const changeJudgement=(policy,frequency)=>{
    setPendingJudgement({policy,frequency});send({type:'analysis_judgement',policy,frequency});
  };
  return <section className="analysis-panel photo-analysis" aria-label="사진 분석">
    <div className="test-setup judgement-setup">
      <label>판정 방식<select aria-label="판정 방식" value={policyKnown?judgement.policy:''} disabled={!known||!policyKnown||s.active||waiting}
        onChange={e=>changeJudgement(e.target.value,judgement.frequency)}>
        {!policyKnown&&<option value="">업데이트 적용 대기</option>}
        <option value="ysi">YSI 테스트</option><option value="jhj">JHJ 테스트</option>
      </select></label>
      <label>빈도<select aria-label="빈도" value={policyKnown?judgement.frequency:''} disabled={!known||!policyKnown||s.active||waiting}
        onChange={e=>changeJudgement(judgement.policy,e.target.value)}>
        {!policyKnown&&<option value="">확인 중</option>}{Object.entries(frequencies).map(([value,label])=><option key={value} value={value}>{label}</option>)}
      </select></label>
      {isYsi?<p className="analysis-note">자주: 점수 0.55 이상 · 가끔: 0.70 이상 · 필요할 때만: 0.85 이상<br/>한 회차의 점수로 판정 · 자동 반복 없음</p>
        :<p className="analysis-note">자주: 연속 1회 · 가끔: 연속 2회 · 필요할 때만: 연속 3회 가능<br/>사진 장수가 아닌 완료된 분석 횟수 · 자동 반복 없음</p>}
    </div>
    {s.diagnostic&&serverKnown&&<div className="test-setup server-setup">
      <label>요청 경로<select aria-label="요청 경로" value={serverTarget} disabled={!known||s.active||waiting}
        onChange={e=>{setPendingTarget(e.target.value);send({type:'analysis_server_target',target:e.target.value});}}>
        <option value="pc">PC 경유 · 노트북 VLM</option><option value="notebook" disabled={!s.analysis_local_available}>노트북 직접(진단)</option>
      </select></label>
      {!s.analysis_local_available&&<p className="analysis-note">직접 연결 설정 없음</p>}
    </div>}
    <div className={'benchmark-variants'+(isYsi?' ysi-variants':'')} role="group" aria-label="측정 모드">
      {availableVariants.map(v=><button key={v} aria-pressed={variant===v} disabled={!known||s.active||waiting}
        onClick={()=>{if(v!==variant){setPendingVariant(v);send({type:'analysis_variant',variant:v});}}}>{variantLabels[v]}</button>)}
    </div>
    <p className="analysis-note" data-testid="variant-description">{known?description[variant]:'측정 모드 확인 중'}</p>
    <div className="test-setup">
      <label>실제 행동<select aria-label="실제 행동" value={scenario} disabled={!known||s.active||waiting} onChange={e=>setScenario(e.target.value)}>
        <option value="">행동 선택</option>{scenarios.map(value=><option key={value}>{value}</option>)}
      </select></label>
      {scenario==='직접 입력'&&<label>행동 직접 입력<input aria-label="행동 직접 입력" maxLength={200} value={custom} disabled={!known||s.active||waiting} onChange={e=>setCustom(e.target.value)}/></label>}
      <div className="analysis-actions">
        <button className="primary" disabled={!known||!policyKnown||s.active||waiting||!s.camera_can_analyze||!action||!!recording?.error}
          onClick={()=>{setPendingRun({before:s.analysis_test?.run_id});send({type:'analyze',scenario:action});}}>테스트 1회</button>
        {running&&<button className="secondary" disabled={!known} onClick={()=>send({type:'cancel_analysis'})}>테스트 취소</button>}
      </div>
      <p className="analysis-note">버튼을 누른 뒤 새 사진 수집 · 완료 후 다음 클릭까지 대기</p>
    </div>
    <div className="photo-collection" data-testid="photo-collection">
      <div className="photo-heading"><h3>사진 수집</h3><strong data-testid="photo-count">{count===null?'확인 중':count+'/'+target}</strong></div>
      <div className="photo-slots" aria-label="사진 선택 간격">
        {(variant==='v1'?[0]:[0,5,10]).map((at,i)=><span key={at} className={count!==null&&i<count?'captured':''}>{at}초</span>)}
      </div>
      <p className="analysis-note">{variant==='v1'?'새 사진 1장 수집 즉시 전송':'5초 간격 · 3장 수집 후 한 번 분석'}</p>
    </div>
    <p className="photo-status" data-testid="analysis-status" role="status">{status}</p>
    {known&&policyKnown&&<div className="judgement-result" aria-label={isYsi?'YSI 점수 판정':'JHJ 연속 판정'}>
      <div className="photo-verdict"><span>{isYsi?'YSI':'JHJ'} 테스트 · {frequencies[judgement.frequency]}</span>
        <strong data-testid="judgement-condition">{judgement.condition_met?'조건 충족':'조건 대기'}{isYsi
          ?` · 점수 ${scoreText(judgement.score)} / 기준 ${thresholdText(judgement.threshold)}`
          :` · 연속 ${Math.min(judgement.streak,judgement.required)}/${judgement.required}`}</strong></div>
      <p className="analysis-note" data-testid="judgement-current">{judgement.action_ready?'최신 관측 조건 충족':judgement.action_gate_reason||'최신 관측 필요'} · 자동 알림 꺼짐</p>
      <ol className="judgement-history" aria-label="최근 3회 판정">{judgement.recent.map(row=><li key={row.run_id}>
        <span>{row.number}회차 · {isYsi?(row.raw_verdict==='error'?'오류':effectiveVerdict(row,true,null)):(rawVerdicts[row.raw_verdict]||'판단불가')}{row.error?' · '+(errors[row.error]||'분석 오류'):''}</span>
        {isYsi&&<span className="benchmark-score">점수 {scoreText(ysiRecord(row)?row.score:null)} · 기준 {thresholdText(ysiRecord(row)?row.threshold:null)}</span>}
        <time dateTime={row.ended_at}>{completedTime(row.ended_at)}</time>
      </li>)}</ol>
      {!judgement.recent.length&&<p className="analysis-note">완료한 분석 없음</p>}
      <div className="photo-verdict" aria-label="최종 판정"><span>최종 판정</span>
        <strong data-testid="judgement-final" role="status">{finalJudgement}</strong></div>
      <p className="analysis-note">같은 시험 문맥의 최근 3회 · 모델·경로·카메라·대화·설정 변경 또는 취소 시 초기화<br/>회차 이력은 시간만으로 만료되지 않음. 최신 관측의 20초 유효성은 별도 확인. 조건 충족은 테스트 판정이며 알림을 실행하지 않음.</p>
    </div>}
    {error&&<p className="notice" role="alert">{errors[s.analysis_error]||'분석 실패'} · {phase==='camera_error'?'카메라 연결을 확인해 주세요.':'다시 시험하려면 테스트 1회를 눌러 주세요.'}</p>}
    {run&&<div className="test-summary" data-testid="test-summary">
      <p>{run.number}회차 · {variantLabels[run.variant]||'모드 확인 중'} · {run.scenario} · {runStatus[run.status]||'상태 확인 중'}{serverLabels[run.server_target]?' · '+serverLabels[run.server_target]:''}</p>
      <div className="test-total"><span>{running?'총 경과':'총 소요'} · 수집 시작부터 응답까지</span><strong data-testid="test-total">{timeText(running?s.analysis_total_elapsed_s:run.total_s)}</strong></div>
      <dl className="benchmark-times test-times">
        <div><dt>사진 수집</dt><dd data-testid="collection-time">{timeText(run.collection_s)}</dd></div>
        <div><dt>전체 왕복</dt><dd data-testid="test-roundtrip">{timeText(run.roundtrip_s)}</dd></div>
      </dl>
      {terminal&&run.total_s==null&&<p className="analysis-note">종료까지 경과 · {timeText(run.elapsed_s)} · 응답 완료 시간 없음</p>}
    </div>}
    {showResult?<div className="photo-result" data-testid="photo-result">
      <h4 data-testid="result-mode">{variantLabels[result.variant]} 사진 분석 결과</h4>
      <p className="analysis-note" data-testid="execution-backend">{result.execution_backend==='notebook'?'VLM 실행 위치 · 노트북':'VLM 실행 위치 미확인'}</p>
      {result.valid&&<p className="observed-action" data-testid="observed-action">{result.now}</p>}
      <div className="photo-verdict"><span>사진 판정</span><strong data-testid="scene-verdict">{isYsi?effectiveVerdict(resultPolicy,result.valid,result.error):verdict(result)}</strong></div>
      {isYsi&&<p className="analysis-note" data-testid="ysi-photo-score">점수 {scoreText(resultPolicy?.score)} · 기준 {thresholdText(resultPolicy?.threshold)}</p>}
      <dl className="benchmark-times">
        <div><dt>모델 추론</dt><dd data-testid="generation-time">{timeText(result.generation_s)}</dd></div>
        <div><dt>VLM 서버 처리</dt><dd data-testid="server-time">{timeText(result.server_s)}</dd></div>
        <div><dt>전체 왕복</dt><dd data-testid="analysis-duration">{timeText(s.analysis_duration_s)}</dd></div>
      </dl>
      {Number.isFinite(result.relay_s)&&result.relay_s>=0&&<dl className="benchmark-times">
        <div><dt>PC 중계 왕복</dt><dd data-testid="relay-time">{timeText(result.relay_s)}</dd></div>
      </dl>}
      <details className="benchmark-details"><summary>측정 상세</summary>
        <p>총 소요: 테스트 수집 시작부터 응답 확인까지. 전체 왕복: 앱 요청 시작부터 응답까지, 사진 수집 제외. VLM 서버 처리는 모델 추론을 포함함. PC 중계 왕복은 PC가 노트북으로 요청한 뒤 응답받기까지이며 VLM 처리를 포함함. 각 시간은 전체 왕복에 포함되므로 서로 더하지 않음. 개별 전송 시간과 화면 표시 지연은 측정하지 않음.</p>
        <dl>{serverKnown&&<><dt>요청 경로</dt><dd>{serverLabels[serverTarget]}</dd></>}<dt>입력 / 출력 토큰</dt><dd>{result.input_tokens??'—'} / {result.output_tokens??'—'}</dd>
          <dt>설정 상한: 픽셀 / 출력 토큰</dt><dd>{result.config?.max_pixels??'—'} / {result.config?.max_new_tokens??'—'}</dd>
          <dt>서버 측정 회차</dt><dd>{result.run_index??'—'} (모델 첫 추론 여부와 다름)</dd>
          <dt>요청 중 모델 로드</dt><dd>{typeof result.model_loaded_for_request==='boolean'?(result.model_loaded_for_request?'예':'아니오'):'—'}</dd>
          <dt>프롬프트 / 언어</dt><dd>{result.config?.prompt_id??'—'} / {result.config?.language??'—'}</dd>
          <dt>판정 기준</dt><dd>{result.config?.verdict_basis??'—'}</dd>
        </dl>
      </details>
    </div>:!error&&<p className="analysis-note" data-testid="result-empty">{disabled?'연결 확인 필요':'분석 결과 대기'}</p>}
    {terminal&&<Review key={run.run_id} run={run} send={send} disabled={!known||waiting} commandError={commandError} recordingError={recording?.error}/>}
    <div className="test-recording" aria-label="테스트 기록">
      <p data-testid="recording-status">{recording?.error?'파일 저장 실패':recording?.pending_count?'파일 저장 대기':recording?.path?`JSONL · ${recording.count}회차 기록`:'첫 테스트부터 JSONL 저장'}</p>
      {recording?.path&&<code data-testid="recording-path">{recording.path}</code>}
      {recording?.error&&<div className="notice" role="alert">{recording.error}
        <button className="secondary" disabled={!known} onClick={()=>send({type:'retry_recording'})}>기록 저장 재시도</button>
      </div>}
    </div>
    <table className="benchmark-comparison" aria-label="모드별 최근 측정">
      <caption>모드별 최근 측정{serverKnown?' · '+serverLabels[serverTarget]:''}</caption><thead><tr><th scope="col">모드</th><th scope="col">총 소요</th><th scope="col">왕복</th><th scope="col">판정</th></tr></thead>
      <tbody>{variants.map(v=>{const row=known?s.analysis_measurements?.[v]:null;
        const m=ysiVariants.includes(v)&&row?.variant!==v?null:row;
        return <tr key={v} data-testid={'measurement-'+v}>
        <th scope="row">{variantLabels[v]}</th><td>{timeText(m?.total_s)}</td><td>{timeText(m?.roundtrip_s)}</td><td>{measurementVerdict(m,v)}
          {(ysiVariants.includes(v)||m?.policy==='ysi')&&m&&<small className="benchmark-score">{ysiRecord(m)?frequencies[m.frequency]:'기준 확인 필요'}<br/>점수 {scoreText(ysiRecord(m)?m.score:null)}<br/>기준 {thresholdText(ysiRecord(m)?m.threshold:null)}</small>}
        </td>
      </tr>;})}</tbody>
    </table>
    <p className="analysis-note">사진에 대한 판단 · 자동 알림 꺼짐<br/>테스트 시 이미지 {known?target:'선택 수'}장 {serverTarget==='pc'?'PC를 거쳐 노트북으로':serverTarget==='notebook'?'노트북에 직접':'서버로'} 전송 · 영상 파일 저장 안 함<br/>측정값·답변 원문·평가는 이 PC의 JSONL 파일에 저장</p>
  </section>;
}
