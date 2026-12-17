import { useEffect, useState } from 'react';
import { message, request } from '../../api';
import type { TaskProcessingStatus } from '../../mobile-types';

export function TaskProcessing({ refresh }: { refresh: number }) {
  const [data, setData] = useState<TaskProcessingStatus | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let loading = false;
    async function load() {
      if (loading || document.visibilityState === 'hidden') return;
      loading = true;
      try {
        const result = await request<TaskProcessingStatus>('task-processing', { signal: controller.signal });
        if (!controller.signal.aborted) { setData(result); setError(''); }
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      } finally { loading = false; }
    }
    void load();
    const timer = window.setInterval(load, 15000);
    document.addEventListener('visibilitychange', load);
    return () => { controller.abort(); clearInterval(timer); document.removeEventListener('visibilitychange', load); };
  }, [refresh]);

  const result = data?.last_result;
  return <section className="card" aria-label="일정 처리 상태">
    <h2>일정 처리</h2>
    {error ? <p role="alert" className="error">일정 처리 조회 실패 · {error}</p> : !data ? <p role="status">일정 처리 조회 중…</p> : <>
      <strong>{data.pending_count ? `대기 ${data.pending_count}회` : '대기 없음'}</strong>
      {data.last_processed_at && result ? <>
        <p className="small muted">마지막 처리 · <time dateTime={data.last_processed_at}>{new Date(data.last_processed_at).toLocaleString('ko-KR')}</time></p>
        <p className="small">{result.created + result.updated + result.cancelled + result.completed
          ? `추가 ${result.created} · 수정 ${result.updated} · 취소 ${result.cancelled} · 완료 ${result.completed}`
          : '일정 변경 없음'}</p>
      </> : <p className="small muted">처리 기록 없음</p>}
    </>}
  </section>;
}
