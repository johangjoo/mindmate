import { useEffect, useState } from 'react';
import { useResource } from '../../api';
import type { UsagePage } from '../../mobile-types';
import { timestamp } from '../../utils/dates';
import { ResourceState } from './Common';

export function durationText(seconds: number) {
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600), minutes = Math.floor(total % 3600 / 60), rest = total % 60;
  return [hours ? `${hours}시간` : '', minutes ? `${minutes}분` : '', `${rest}초`].filter(Boolean).join(' ');
}

export function UsageHistory({ enabled }: { enabled: boolean }) {
  const [cursors, setCursors] = useState<string[]>([]);
  const cursor = cursors.at(-1);
  const history = useResource<UsagePage>(enabled ? 'usage' + (cursor ? '?before=' + encodeURIComponent(cursor) : '') : null);
  useEffect(() => {
    if (!enabled || cursor) return;
    const timer = setInterval(() => { if (document.visibilityState === 'visible') history.reload(); }, 15000);
    return () => clearInterval(timer);
  }, [enabled, cursor, history.reload]);
  return <article className="card usage-history">
    <div className="row between wrap"><h2>대화 사용시간</h2>{enabled && <button onClick={() => { setCursors([]); history.reload(); }}>사용시간 새로고침</button>}</div>
    {!enabled ? <p className="muted">사용시간 연결 준비 중</p> : <>
      <p className="small muted">대화 연결부터 종료까지 · 대기 모드 제외</p>
      <ResourceState {...history}/>
      {history.data?.items.length === 0 && <p>사용 기록이 없습니다.</p>}
      {history.data?.items.map(item => <div className="usage-entry" key={item.usage_id}>
        <div className="row between wrap"><strong>{durationText(item.duration_seconds)}</strong><span className="pill">{item.status === 'active' ? '대화 중' : item.status === 'completed' ? '종료' : '연결 끊김'}</span></div>
        <p className="small">시작 {timestamp(item.started_at)}<br/>종료 {item.ended_at ? timestamp(item.ended_at) : '—'}</p>
        {item.status === 'active' && <p className="small muted">마지막 수신 기준 · 15초마다 갱신</p>}
        {item.confirmed_only && <p className="small muted">마지막 연결 확인까지 기록</p>}
      </div>)}
      <div className="row wrap">
        {cursors.length > 0 && <button disabled={history.loading} onClick={() => setCursors(v => v.slice(0, -1))}>이전 기록 페이지</button>}
        {history.data?.next_cursor && <button disabled={history.loading} onClick={() => setCursors(v => [...v, history.data!.next_cursor!])}>다음 기록 페이지</button>}
      </div>
    </>}
  </article>;
}
