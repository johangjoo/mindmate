import { useEffect, useState } from 'react';
import { message, request } from '../../api';

type Counts = { pending_count: number; batch_size: number };

export function PendingMemory({ refresh }: { refresh: number }) {
  const [data, setData] = useState<Counts | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let loading = false;
    async function load() {
      if (loading || document.visibilityState === 'hidden') return;
      loading = true;
      try {
        const counts = await request<Counts>('memory-pending', { signal: controller.signal });
        if (!controller.signal.aborted) { setData(counts); setError(''); }
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      } finally { loading = false; }
    }
    void load();
    const timer = window.setInterval(load, 15000);
    document.addEventListener('visibilitychange', load);
    return () => { controller.abort(); clearInterval(timer); document.removeEventListener('visibilitychange', load); };
  }, [refresh]);
  if (error) return <p role="alert" className="error">정리 대기 조회 실패 · {error}</p>;
  if (!data) return <p role="status">정리 대기 조회 중…</p>;
  const remaining = Math.max(0, data.batch_size - data.pending_count);
  return <div className="card row between wrap" aria-label="일반 기억 정리 상태"><strong>기억 정리 대기 {data.pending_count}/{data.batch_size}</strong>
    <span className="small muted">{remaining ? `대화 ${remaining}회 후 정리` : '정리 기준 도달'}</span></div>;
}
