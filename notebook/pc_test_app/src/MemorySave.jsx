import React from 'react';

const object=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
const count=value=>Number.isSafeInteger(value)&&value>=0;
const optionalCount=value=>value==null||count(value);
const uuid=value=>typeof value==='string'&&[32,36].includes(value.length)
  &&/^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i.test(value);
const operations={created:'생성',updated:'변경',cancelled:'취소',completed:'완료'};
const validCounts=value=>value==null||(object(value)&&Object.keys(value).length===4
  &&Object.keys(operations).every(key=>Object.hasOwn(value,key)&&count(value[key])));
const rawLabels={idle:'원문 저장 · 기록 없음',pending:'원문 저장 대기',saved:'원문 저장 완료',unknown:'원문 저장 확인 필요'};
const taskLabels={idle:'일정 처리 · 기록 없음',pending:'일정 처리 대기',done:'일정 처리 완료',busy:'일정 처리 중',
  remaining:'일정 처리 대기',not_registered:'일정 처리 등록 없음',unknown:'일정 처리 확인 필요'};
const memoryLabels={idle:'일반 기억 · 기록 없음',pending:'일반 기억 정리 대기',waiting:'일반 기억 정리 대기',
  saved:'일반 기억 정리 완료',not_queued:'일반 기억 정리 대상 아님',unknown:'일반 기억 정리 확인 필요'};

export default function MemorySave({value,connected}) {
  const known=object(value)&&value.schema===2&&count(value.operation_id)
    &&['idle','saving','result'].includes(value.status)&&(value.session_id===null||uuid(value.session_id));
  let text=!connected?'저장 상태 연결 확인 필요':!known?'저장 상태 확인 전'
    :value.status==='idle'?'이번 실행 저장 기록 없음':value.status==='saving'?'대화 저장 · 일정·기억 처리 확인 중':null;
  if(text!==null)return <p className="subtle" data-testid="memory-save-state" role="status">{text}</p>;

  const raw=object(value.raw)&&Object.hasOwn(rawLabels,value.raw.status)
    &&(value.raw.status!=='saved'||uuid(value.session_id))?value.raw.status:'unknown';
  const tasks=object(value.tasks)&&Object.hasOwn(taskLabels,value.tasks.status)
    &&validCounts(value.tasks.counts)&&optionalCount(value.tasks.remaining)
    &&(value.tasks.status!=='done'||(raw==='saved'&&value.tasks.session_id===value.session_id))?value.tasks.status:'unknown';
  const memory=object(value.memory)&&Object.hasOwn(memoryLabels,value.memory.status)
    &&optionalCount(value.memory.pending_count)?value.memory.status:'unknown';
  const taskCounts=tasks==='done'&&value.tasks.counts?Object.entries(operations)
    .filter(([key])=>value.tasks.counts[key]>0).map(([key,label])=>`${label} ${value.tasks.counts[key]}`).join(' · '):'';
  let taskText=taskLabels[tasks],memoryText=memoryLabels[memory];
  if(taskCounts)taskText+=' · '+taskCounts;
  if(memory==='waiting')memoryText+=count(value.memory.pending_count)?` ${value.memory.pending_count}/5`:' · 회차 확인 필요';
  else if(memory==='saved'&&value.memory.pending_count>0)memoryText+=` · 대기 ${value.memory.pending_count}/5`;
  return <div data-testid="memory-save-state" aria-label="대화 저장 상태" role="status">
    <p className="analysis-note" data-testid="memory-save-raw">{rawLabels[raw]}</p>
    <p className="analysis-note" data-testid="memory-save-tasks">{taskText}</p>
    <p className="analysis-note" data-testid="memory-save-memory">{memoryText}</p>
  </div>;
}
