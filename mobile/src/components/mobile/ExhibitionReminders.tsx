import { useState } from 'react';
import { message, request, useResource } from '../../api';
import { Modal, ResourceState } from './Common';

type Inventory = {
  enabled: boolean; version: string; used_count: number; outside_window_count: number;
  busy: boolean; needs_schedule: boolean; within_allowed_time: boolean; title: string | null;
};
type Operation = { action: 'prepare' | 'reset'; version: string; count: number; title: string | null };
const path = 'exhibition/reminders';

export function ExhibitionReminders() {
  const inventory = useResource<Inventory>(path);
  const [operation, setOperation] = useState<Operation | null>(null);
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const data = inventory.data;
  if (!data && inventory.error) return <ResourceState {...inventory}/>;
  if (!data?.enabled && !operation && !notice) return null;

  const open = (action: Operation['action']) => {
    if (!data) return;
    setError(''); setNotice('');
    setOperation({ action, version: data.version, count: data.used_count, title: data.title });
  };
  const submit = async () => {
    if (!operation || busy) return;
    setError(''); setBusy(true);
    try {
      const result = await request<{ prepared: boolean; restored: number }>(path, { method: 'POST',
        body: { action: operation.action, confirm: true, version: operation.version,
          ...(operation.action === 'prepare' ? {title: title.trim()} : {}) } });
      setOperation(null);
      setNotice(result.prepared ? '알람 등록 완료' : '알람 초기화 완료');
      inventory.reload();
      window.dispatchEvent(new Event('mindmate:tasks-changed'));
    } catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  };
  return <article className="card">
    <div className="row between wrap"><h2>알람 등록</h2><button disabled={busy} onClick={() => {setNotice(''); inventory.reload();}}>새로고침</button></div>
    {data?.enabled && <>
      {data.title && <p><strong>{data.title}</strong></p>}
      <p>복원할 알람 {data.used_count}개</p>
      {!!data.outside_window_count && <p className="small muted">알림 기간 밖 {data.outside_window_count}개 · 할 일에서 날짜 변경</p>}
      {!data.within_allowed_time && <p className="small muted">현재 알림 허용 시간 밖</p>}
      {data.busy && <p role="status">알림 진행 중 · 종료 후 새로고침</p>}
      <div className="row wrap">
        {!data.title && <button disabled={data.busy} onClick={() => open('prepare')}>알람 등록</button>}
        <button disabled={data.busy || (!data.used_count && !data.needs_schedule)} onClick={() => open('reset')}>알람 초기화</button>
      </div>
    </>}
    {notice && <p className="success" role="status">{notice}</p>}
    {operation && <Modal title={operation.action === 'prepare' ? '알람 등록' : '알람 초기화'} close={() => setOperation(null)} busy={busy}>
      {operation.action === 'prepare'
        ? <><label htmlFor="exhibition-alarm-title">알람 제목</label><input id="exhibition-alarm-title" maxLength={150} value={title} onChange={e => setTitle(e.target.value)}/></>
        : <><p>사용한 알람 {operation.count}개의 전달 기록을 지우고 다시 알릴 수 있도록 복원합니다.</p>
          {operation.title && <p className="small muted">등록한 알람의 날짜가 오늘로 바뀝니다.</p>}</>}
      {error && <div role="alert" className="error"><p>{error}</p><button onClick={() => {setOperation(null); inventory.reload();}}>닫고 새로고침</button></div>}
      <div className="row end"><button disabled={busy} onClick={() => setOperation(null)}>취소</button>
        <button className="primary" disabled={busy || (operation.action === 'prepare' && !title.trim())} onClick={submit}>{busy ? '처리 중…' : operation.action === 'prepare' ? '등록' : '초기화'}</button></div>
    </Modal>}
  </article>;
}
