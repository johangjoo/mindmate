import { useCallback, useEffect, useRef, useState } from 'react';
import { message, request, RequestError } from '../../api';
import type { Task } from '../../mobile-types';

const PAGE_SIZE = 100;
type Bucket = 'pending_upcoming' | 'pending_overdue';
type State = { data: Task[] | null; loading: boolean; loadingMore: boolean; error: string; hasMore: boolean };

function useTaskBucket(bucket: Bucket) {
  const [state, setState] = useState<State>({ data: null, loading: true, loadingMore: false, error: '', hasMore: false });
  const actions = useRef({ reset: () => {}, more: () => {} });
  useEffect(() => {
    let active = true, busy = false, generation = 0;
    let pages: Task[][] = [];
    let controller: AbortController | null = null;
    async function load(mode: 'reset' | 'refresh' | 'more') {
      if (!active || (busy && mode !== 'reset')) return;
      if (mode === 'more' && (!pages.length || pages.at(-1)!.length < PAGE_SIZE)) return;
      controller?.abort();
      const signal = (controller = new AbortController()).signal;
      const run = ++generation;
      busy = true;
      setState(previous => ({ ...previous, error: '', loading: mode !== 'more', loadingMore: mode === 'more' }));
      try {
        const next: Task[][] = mode === 'more' ? [...pages] : [];
        const first = mode === 'more' ? pages.length : 0;
        const count = mode === 'refresh' ? Math.max(1, pages.length) : 1;
        // Revalidate only the pages the user has already opened. Never walk
        // the whole history automatically or alter the server's bucket order.
        for (let page = first; page < first + count; page++) {
          const rows = await request<Task[]>(`tasks?bucket=${bucket}&limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`, { signal });
          if (!Array.isArray(rows) || rows.length > PAGE_SIZE) throw new RequestError('할 일 목록을 확인하지 못했습니다.', 502);
          if (!active || run !== generation) return;
          next.push(rows);
          if (rows.length < PAGE_SIZE) break;
        }
        pages = next;
        const unique = new Map<number, Task>();
        for (const row of pages.flat()) unique.set(row.task_id, row);
        setState({ data: [...unique.values()], loading: false, loadingMore: false, error: '', hasMore: pages.at(-1)!.length === PAGE_SIZE });
      } catch (error) {
        if (active && run === generation && !signal.aborted)
          setState(previous => ({ ...previous, loading: false, loadingMore: false, error: message(error) }));
      } finally { if (run === generation) busy = false; }
    }
    const reset = () => { void load('reset'); };
    const refresh = () => { if (document.visibilityState === 'visible') void load('refresh'); };
    actions.current = { reset, more: () => { void load('more'); } };
    reset();
    const timer = window.setInterval(refresh, 5000);
    window.addEventListener('mindmate:tasks-changed', reset);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      active = false; controller?.abort(); clearInterval(timer);
      window.removeEventListener('mindmate:tasks-changed', reset);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [bucket]);
  const reload = useCallback(() => actions.current.reset(), []);
  const loadMore = useCallback(() => actions.current.more(), []);
  return { ...state, reload, loadMore };
}

export function useTaskManagement() {
  const upcoming = useTaskBucket('pending_upcoming');
  const overdue = useTaskBucket('pending_overdue');
  const reload = useCallback(() => { upcoming.reload(); overdue.reload(); }, [upcoming.reload, overdue.reload]);
  return { upcoming, overdue, reload };
}
