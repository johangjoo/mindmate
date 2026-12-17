import { useMemo, useState } from 'react';
import { RefreshCw, Search, Trash2, Pencil, MessageCircle, Brain, ChevronDown } from 'lucide-react';
import { request, message, useResource } from '../../api';
import type { Capabilities, Fact, SessionRecord } from '../../mobile-types';
import { dateInZone } from '../../utils/dates';
import { Modal, Notice, ResourceState } from './Common';
import { PendingMemory } from './PendingMemory';
import { TaskProcessing } from './TaskProcessing';

export function MemoryView({ caps }: { caps: Capabilities }) {
  const [mode, setMode] = useState<'facts' | 'sessions'>('facts');
  const resource = useResource<Fact[] | SessionRecord[]>(mode);
  const [refresh, setRefresh] = useState(0);
  const [selection, setSelection] = useState<{ start: string; end: string; label: string } | null>(null);
  const [pickerOpen, setPickerOpen] = useState(true);
  const [resultsOpen, setResultsOpen] = useState(false);
  const [rangeStart, setRangeStart] = useState('');
  const [rangeEnd, setRangeEnd] = useState('');
  const [search, setSearch] = useState('');
  const [target, setTarget] = useState<{ kind: 'edit' | 'delete' | 'extract'; item: Fact | SessionRecord } | null>(null);
  const [content, setContent] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const itemDate = (item: Fact | SessionRecord) => {
    if (mode === 'sessions') return (item as SessionRecord).session_date?.slice(0, 10) ?? '';
    const fact = item as Fact;
    return fact.created_at && Number.isFinite(Date.parse(fact.created_at)) ? dateInZone(new Date(fact.created_at)) : fact.event_time?.slice(0, 10) ?? '';
  };
  const days = new Map<string, number>();
  for (const item of resource.data ?? []) { const day = itemDate(item); if (day) days.set(day, (days.get(day) ?? 0) + 1); }
  const select = (start: string, end: string, label: string) => {
    setSelection({ start, end, label }); setPickerOpen(false); setResultsOpen(true);
  };
  const rows = useMemo(() => (resource.data ?? []).filter(item => {
    const fact = item as Fact, session = item as SessionRecord;
    const date = itemDate(item);
    const body = mode === 'facts' ? fact.content : (session.transcript ?? []).map(t => t.text).join(' ');
    return selection && (!selection.start || date >= selection.start) && (!selection.end || date <= selection.end) && (!search || body?.toLocaleLowerCase().includes(search.toLocaleLowerCase()));
  }).sort((a, b) => mode === 'facts'
    ? (Date.parse((b as Fact).created_at) || 0) - (Date.parse((a as Fact).created_at) || 0) || (b as Fact).memory_id - (a as Fact).memory_id
    : itemDate(b).localeCompare(itemDate(a)) || String((b as SessionRecord).session_id).localeCompare(String((a as SessionRecord).session_id), undefined, { numeric: true })), [resource.data, selection, search, mode]);
  const open = (kind: 'edit' | 'delete' | 'extract', item: Fact | SessionRecord) => {
    setTarget({ kind, item }); setContent((item as Fact).content ?? ''); setError('');
  };
  const perform = async () => {
    if (!target || busy) return;
    setBusy(true); setError('');
    try {
      if (target.kind === 'extract') await request('sessions/' + (target.item as SessionRecord).session_id + '/extract', { method: 'POST', body: { confirm: true } });
      else await request('facts/' + (target.item as Fact).memory_id, {
        method: target.kind === 'delete' ? 'DELETE' : 'PATCH',
        body: target.kind === 'delete' ? { confirm: true } : { content, expected_content: (target.item as Fact).content },
      });
      setTarget(null); setNotice(target.kind === 'extract' ? '추출 완료' : target.kind === 'delete' ? '삭제 완료' : '저장 완료'); resource.reload();
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  };
  return <section>
    <div className="section-heading"><h1>기억</h1><button className="icon-button" onClick={() => { resource.reload(); setRefresh(n => n + 1); }} aria-label="기억 새로고침"><RefreshCw size={20}/></button></div>
    {caps.memoryPending && <PendingMemory refresh={refresh}/>}
    {caps.taskProcessing && <TaskProcessing refresh={refresh}/>}
    <div className="segment" aria-label="기억 보기 방식">
      <button aria-pressed={mode === 'facts'} onClick={() => { setMode('facts'); setNotice(''); }}><Brain size={17}/>기억</button>
      <button aria-pressed={mode === 'sessions'} onClick={() => { setMode('sessions'); setNotice(''); }}><MessageCircle size={17}/>대화 원문</button>
    </div>
    <div className="card filters">
      <label className="search"><Search size={18}/><input aria-label="기억 검색" placeholder="기억 내용 검색" value={search} onChange={e => setSearch(e.target.value)}/></label>
      <button className="wide date-toggle" aria-expanded={pickerOpen} aria-controls="memory-dates" onClick={() => setPickerOpen(!pickerOpen)}>{selection?.label ?? '날짜 선택'}<ChevronDown size={18}/></button>
      {pickerOpen && <div id="memory-dates" className="expand-content">
        <div className="date-list" aria-label="날짜 목록">
          <button onClick={() => select('', '', '전체')}><span>전체</span><span className="muted small">{resource.data?.length ?? 0}건</span></button>
          {[...days].sort(([a], [b]) => b.localeCompare(a)).map(([day, count]) => <button key={day} onClick={() => select(day, day, day)}><time>{day}</time><span className="muted small">{count}건</span></button>)}
        </div>
        <div className="date-range"><label>시작일<input type="date" value={rangeStart} max={rangeEnd || undefined} onChange={e => setRangeStart(e.target.value)}/></label><label>종료일<input type="date" value={rangeEnd} min={rangeStart || undefined} onChange={e => setRangeEnd(e.target.value)}/></label></div>
        <button className="wide" disabled={!rangeStart || !rangeEnd || rangeStart > rangeEnd} onClick={() => select(rangeStart, rangeEnd, rangeStart + ' ~ ' + rangeEnd)}>기간 적용</button>
      </div>}
    </div>
    {notice && <p role="status" className="success">{notice}</p>}
    <ResourceState {...resource}/>
    {selection && <button className="wide date-toggle" aria-expanded={resultsOpen} aria-controls="memory-results" onClick={() => setResultsOpen(!resultsOpen)}><span>{selection.label} · {rows.length}건</span><span className="row small">최신순<ChevronDown size={18}/></span></button>}
    {selection && resultsOpen && <div id="memory-results" className="expand-content">
    {resource.data && !rows.length && <div className="card empty">조건에 맞는 {mode === 'facts' ? '기억이' : '대화가'} 없습니다.</div>}
    {mode === 'facts' && rows.map(row => {
      const fact = row as Fact;
      return <article className="card memory-card" key={fact.memory_id}>
        <div className="row between"><span className="pill">{fact.scope === 'character_private' ? fact.owner_character_id === 'cooking' ? '요리 메이트' : '공부 메이트' : '공통 기억'}</span><time className="muted small">{itemDate(fact)}</time></div>
        <p className="memory-text">{fact.content}</p>
        <div className="tags">{(fact.domain_tags ?? []).map(tag => <span key={tag}>#{tag}</span>)}</div>
        {fact.valid_until && <p className="muted small">유효기간: {fact.valid_until} 이전</p>}
        <div className="row end">{caps.factEdit && <button onClick={() => open('edit', fact)}><Pencil size={15}/>수정</button>}{caps.factDelete && <button className="danger-text" onClick={() => open('delete', fact)}><Trash2 size={15}/>삭제</button>}</div>
      </article>;
    })}
    {mode === 'sessions' && rows.map(row => {
      const session = row as SessionRecord;
      return <article className="card" key={session.session_id}>
        <h3>{session.session_date} 대화</h3>
        <details><summary>대화 원문 보기 · {(session.transcript ?? []).length}개 발화</summary>
          <ol className="transcript">{(session.transcript ?? []).map((turn, i) => <li key={i} className={turn.role === 'user' ? 'user-turn' : ''}><strong>{turn.role === 'user' ? '나' : '메이트'}</strong><p>{turn.text}</p></li>)}</ol>
        </details>
        <button disabled={!caps.extract} onClick={() => open('extract', session)}>이 대화에서 기억 추출</button>
      </article>;
    })}
    </div>}
    {target && <Modal title={target.kind === 'delete' ? '기억 삭제' : target.kind === 'edit' ? '기억 수정' : '기억 추출'} close={() => setTarget(null)} busy={busy}>
      {target.kind === 'edit' ? <><label htmlFor="memory-edit-content">내용</label><textarea id="memory-edit-content" value={content} onChange={e => setContent(e.target.value)} maxLength={10000} rows={5}/></> :
        target.kind === 'delete' ? <><p className="memory-text">{(target.item as Fact).content}</p><Notice>영구 삭제 · 원문과 기존 요약 유지. 원문 재추출 시 재생성 가능.</Notice></> :
        <Notice>기억·일정 저장 및 API 비용 발생 · 15분 이상 소요 가능. 연결 중단 시 결과 확인 후 재시도.</Notice>}
      {error && <div role="alert" className="error"><p>{error}</p><button disabled={busy} onClick={() => { setTarget(null); resource.reload(); }}>닫고 새로고침</button></div>}
      <div className="row end"><button disabled={busy} onClick={() => setTarget(null)}>취소</button><button className={target.kind === 'delete' ? 'danger' : 'primary'} disabled={busy || (target.kind === 'edit' && !content.trim())} onClick={perform}>{busy ? '처리 중…' : target.kind === 'delete' ? '영구 삭제' : target.kind === 'edit' ? '저장' : '비용·저장 변경 확인 후 추출'}</button></div>
    </Modal>}
  </section>;
}
