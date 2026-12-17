import { useEffect, useRef, useState } from 'react';
import { message, request, useResource } from '../../api';
import { Modal, ResourceState } from './Common';
import { VoiceCapture } from './VoiceCapture';
import type { Library, Voice } from './voice-types';

const statuses = { processing: '대사 분석 중', review: '대사 확인 필요', ready: '등록 완료', error: '음성 처리 실패' };

export function VoiceLibrary({ selectionChange, libraryChanged }: { selectionChange: number; libraryChanged: () => void }) {
  const [open, setOpen] = useState(false);
  return <article className="card"><details open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>목소리 등록·관리</summary>
    {open && <VoiceList key={selectionChange} libraryChanged={libraryChanged}/>}
  </details></article>;
}
function VoiceList({ libraryChanged }: { libraryChanged: () => void }) {
  const resource = useResource<Library>('voices');
  const [registering, setRegistering] = useState(false);
  const [review, setReview] = useState<Voice | null>(null);
  const [draft, setDraft] = useState('');
  const [removing, setRemoving] = useState<Voice | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const data = resource.data;
  const pending = data?.voices.some(v => v.status === 'processing');
  useEffect(() => {
    if (!pending || busy || review || removing || registering) return;
    const timer = setTimeout(resource.reload, 2000);
    return () => clearTimeout(timer);
  }, [pending, busy, review, removing, registering, resource.reload]);
  async function act(path: string, method: string, body: unknown) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError('');
    try {
      await request(path, { method, body, signal: controller.signal });
      if (!controller.signal.aborted) { setReview(null); setRemoving(null); resource.reload(); libraryChanged(); }
    } catch (e) { if (!controller.signal.aborted) setError(message(e)); }
    finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  const selection = data?.selection;
  const errorNode = error && <p className="error" role="alert">{error}</p>;
  return <>
    <div className="row between wrap"><button disabled={resource.loading || busy} onClick={() => { setError(''); resource.reload(); }}>목록 새로고침</button>
      <button onClick={() => { setError(''); setRegistering(true); }} disabled={!data || busy || pending || data.voices.length >= data.limits.max_voices}>목소리 등록</button></div>
    <ResourceState {...resource}/>
    {data?.voices.length === 0 && <p>등록된 목소리가 없습니다.</p>}
    {data && data.voices.length >= data.limits.max_voices && <p className="small muted">등록 한도 {data.limits.max_voices}개</p>}
    {data?.voices.map(v => {
      const selected = selection?.voice_id === v.voice_id;
      const latest = selected && selection.revision === v.revision;
      return <section key={v.voice_id} aria-label={'목소리 ' + v.name} className="usage-entry">
        <div className="row between wrap"><strong>{v.name}</strong><span className="pill">{selected ? latest ? '선택됨' : '이전 대사 선택됨' : statuses[v.status]}</span></div>
        {typeof v.duration_s === 'number' && <p className="small muted">{v.duration_s.toFixed(1)}초{v.detected_language ? ' · '+v.detected_language : ''}</p>}
        <div className="row wrap">
          {(v.status === 'review' || v.status === 'ready') && <button disabled={busy || selected} onClick={() => { setError(''); setReview(v); setDraft(v.transcript); }}>{v.status === 'review' ? '대사 확인' : '대사 수정'}</button>}
          {v.status !== 'processing' && <button className="danger-text" disabled={busy || selected} onClick={() => { setError(''); setRemoving(v); }}>삭제</button>}
        </div>
        {selected && <p className="small muted">다른 목소리를 저장한 후 수정·삭제할 수 있습니다.</p>}
      </section>;
    })}
    {!review && !removing && errorNode}
    {registering && <VoiceCapture close={() => setRegistering(false)} uploaded={() => { setRegistering(false); resource.reload(); libraryChanged(); }}/>}
    {review && <Modal title="대사 확인" busy={busy} close={() => { setReview(null); setError(''); }}>
      <p>{review.name}</p><label htmlFor="mobile-voice-transcript">대사</label><textarea id="mobile-voice-transcript" rows={4} maxLength={2000} value={draft} disabled={busy} onChange={e => setDraft(e.target.value)}/>
      {errorNode}<div className="row end"><button disabled={busy} onClick={() => { setReview(null); setError(''); }}>취소</button>
        <button className="primary" disabled={busy || !draft.trim() || (review.status === 'ready' && draft.trim() === review.transcript)} onClick={() => act('voices/' + review.voice_id,'PATCH',{ transcript: draft.trim() })}>{busy ? '저장 중…' : '대사 저장'}</button></div>
    </Modal>}
    {removing && <Modal title="목소리 삭제" busy={busy} close={() => { setRemoving(null); setError(''); }}>
      <p>{removing.name}</p><p className="small muted">등록 음성과 대사를 영구 삭제합니다.</p>{errorNode}
      <div className="row end"><button disabled={busy} onClick={() => { setRemoving(null); setError(''); }}>취소</button><button className="danger" disabled={busy} onClick={() => act('voices/' + removing.voice_id,'DELETE',{ confirm: true })}>{busy ? '삭제 중…' : '삭제'}</button></div>
    </Modal>}
  </>;
}
