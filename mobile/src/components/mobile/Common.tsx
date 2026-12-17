import { useEffect, useRef, type ReactNode } from 'react';
import { RefreshCw, X } from 'lucide-react';
export function Notice({ children }: { children: ReactNode }) {
  return <div className="notice">{children}</div>;
}
export function ResourceState({ loading, error, reload }: { loading: boolean; error: string; reload: () => void }) {
  if (loading) return <p role="status" className="empty">불러오는 중…</p>;
  if (error) return <div className="error" role="alert"><p>{error}</p><button onClick={reload}><RefreshCw size={16}/>다시 시도</button></div>;
  return null;
}
export function Modal({ title, children, close, busy = false }: { title: string; children: ReactNode; close: () => void; busy?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog ref={ref} onCancel={e => { e.preventDefault(); if (!busy) close(); }} aria-label={title}>
    <div className="modal-title"><h2>{title}</h2><button disabled={busy} onClick={close} aria-label="닫기"><X size={20}/></button></div>{children}
  </dialog>;
}
