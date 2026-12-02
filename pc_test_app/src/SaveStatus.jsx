import React from 'react';

const LABELS = {
  raw: {idle:'기록 없음',off:'저장 꺼짐',waiting:'대화 종료 대기',saving:'저장 중',saved:'저장 완료',failed:'저장 미확인',unknown:'미확인',empty:'저장할 대화 없음'},
  tasks: {idle:'기록 없음',off:'저장 꺼짐',waiting:'처리 대기',processing:'처리 중',done:'처리 완료',busy:'다른 처리 대기',remaining:'남은 일정 처리 대기',unknown:'미확인',failed:'처리 실패',skipped:'사용자 발화 없음'},
  memory: {idle:'기록 없음',off:'저장 꺼짐',waiting:'정리 대기',processing:'처리 중',saved:'정리 완료',busy:'다른 처리 대기',unknown:'미확인',failed:'정리 실패',skipped:'사용자 발화 없음'},
};

export default function SaveStatus({value}) {
  if(!value || value.raw==='idle') return null;
  const counts=value.task_counts;
  return <section className="save-status" aria-label="대화 저장 상태" aria-live="polite">
    <h3>대화 저장 상태</h3>
    <dl>{[['raw','원문 저장'],['tasks','일정 처리'],['memory','기억 정리']].map(([key,title])=><React.Fragment key={key}>
      <dt>{title}</dt><dd data-testid={`save-${key}`}>{LABELS[key][value[key]]||'미확인'}{key==='memory'&&Number.isInteger(value.pending_count)&&` · ${value.pending_count}회 대기`}</dd>
    </React.Fragment>)}</dl>
    {counts&&<p>등록 {counts.create} · 수정 {counts.update} · 취소 {counts.cancel} · 완료 {counts.complete}</p>}
    {value.message&&<p>{value.message}</p>}
  </section>;
}
