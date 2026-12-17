import { useState } from 'react';
import { CalendarDays, RefreshCw } from 'lucide-react';
import { request, message } from '../../api';
import type { Capabilities, Task } from '../../mobile-types';
import { taskWhen } from '../../utils/dates';
import { Modal, ResourceState } from './Common';
import { useTaskManagement } from './useTaskManagement';
import { TaskProcessing } from './TaskProcessing';
export function TaskView({ caps }: { caps: Capabilities }) {
  const { upcoming, overdue, reload } = useTaskManagement();
  const [edit, setEdit] = useState<Task | null>(null);
  const [editMode, setEditMode] = useState<'edit' | 'reschedule'>('edit');
  const [original, setOriginal] = useState<Task | null>(null);
  const [remove, setRemove] = useState<Task | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [refresh, setRefresh] = useState(0);
  const sections = { upcoming, overdue };
  const changedDate = !!edit && !!original && (edit.due_date !== original.due_date || edit.due_time?.slice(0, 5) !== original.due_time?.slice(0, 5));
  const beginEdit = (task: Task, mode: 'edit' | 'reschedule') => {
    setEdit(task); setOriginal(task); setEditMode(mode); setError('');
  };
  const save = async () => {
    if (!edit || busy) return;
    setBusy(true); setError('');
    try {
      await request('tasks/' + edit.task_id, { method: 'PATCH', body: { ...edit, due_time: edit.due_time?.slice(0, 5) || null } });
      setEdit(null); setNotice(editMode === 'reschedule' ? '연기 완료' : '저장 완료'); reload();
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  };
  const deleteTask = async () => {
    if (!remove || busy) return;
    setBusy(true); setError('');
    try {
      await request('tasks/' + remove.task_id, { method: 'DELETE', body: { confirm: true, revision: remove.revision } });
      setRemove(null); setNotice('삭제 완료'); reload();
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  };
  return <section>
    <div className="section-heading"><h1>할 일</h1><button className="icon-button" aria-label="할 일 새로고침" onClick={() => { reload(); setRefresh(value => value + 1); }}><RefreshCw size={20}/></button></div>
    {caps.taskProcessing && <TaskProcessing refresh={refresh}/>}
    {notice && <p role="status" className="success">{notice}</p>}
    {upcoming.data && overdue.data && !upcoming.data.length && !overdue.data.length && !upcoming.error && !overdue.error && <div className="card empty"><CalendarDays size={30}/><p>할 일이 없습니다.</p></div>}
    {(['upcoming', 'overdue'] as const).map(section => {
      const group = sections[section];
      return (!!group.data?.length || group.loading || !!group.error) && <section key={section} aria-label={section === 'upcoming' ? '예정된 할 일' : '기한 지난 할 일'}>
      <h2>{section === 'upcoming' ? '예정' : '기한 지남'} {group.data && <span className="small muted">{group.data.length}개 조회</span>}</h2>
      <ResourceState loading={group.loading && !group.data} error={group.error} reload={group.reload}/>
      {(group.data ?? []).map(t => <article className="card" key={t.task_id}>
      <h3>{t.title}</h3><p>{taskWhen(t)}</p>
      {t.reminder_not_before && <p className="muted small">알림 시작: {new Date(t.reminder_not_before).toLocaleString('ko-KR', { timeZone: t.timezone })}</p>}
      <div className="row end wrap">{caps.taskEdit && t.revision !== undefined && <>
        <button onClick={() => beginEdit(t, 'reschedule')}>연기</button>
        <button onClick={() => beginEdit(t, 'edit')}>수정</button>
      </>}
      {caps.taskDelete && t.revision !== undefined && <button className="danger-text" onClick={() => { setRemove(t); setError(''); }}>삭제</button>}</div>
    </article>)}
      {group.hasMore && <button className="wide" aria-label={section === 'upcoming' ? '예정 더 보기' : '지난 할 일 더 보기'} disabled={group.loading || group.loadingMore} onClick={group.loadMore}>{group.loadingMore ? '불러오는 중…' : '더 보기'}</button>}
    </section>;
    })}
    {edit && <Modal title={editMode === 'reschedule' ? '할 일 연기' : '할 일 관리'} close={() => setEdit(null)} busy={busy}>
      {editMode === 'edit' ? <><label htmlFor="task-edit-title">할 일</label><textarea id="task-edit-title" rows={2} maxLength={500} value={edit.title} onChange={e => setEdit({ ...edit, title: e.target.value })}/></> : <><p>{edit.title}</p><p className="small muted">기존 일정: {taskWhen(original!)}</p></>}
      <label>날짜<input type="date" value={edit.due_date ?? ''} onChange={e => setEdit({ ...edit, due_date: e.target.value || null, due_time: e.target.value ? edit.due_time : null })}/></label>
      <label>시간 (선택)<input type="time" disabled={!edit.due_date} value={edit.due_time?.slice(0, 5) ?? ''} onChange={e => setEdit({ ...edit, due_time: e.target.value || null })}/></label>
      <p className="muted small">시간대: {edit.timezone}</p>
      {error && <div role="alert" className="error"><p>{error}</p><button disabled={busy} onClick={() => { setEdit(null); reload(); }}>닫고 새로고침</button></div>}
      <div className="row end"><button disabled={busy} onClick={() => setEdit(null)}>취소</button><button className="primary" disabled={busy || !edit.title.trim() || !edit.due_date || (editMode === 'reschedule' && !changedDate)} onClick={save}>{busy ? '저장 중…' : '저장'}</button></div>
    </Modal>}
    {remove && <Modal title="할 일 삭제" close={() => setRemove(null)} busy={busy}>
      <p>{remove.title}</p><p className="small muted">삭제하면 이 일정의 알림도 중단됩니다. 대화 원문은 유지됩니다.</p>
      {error && <div role="alert" className="error"><p>{error}</p><button disabled={busy} onClick={() => { setRemove(null); reload(); }}>닫고 새로고침</button></div>}
      <div className="row end"><button disabled={busy} onClick={() => setRemove(null)}>취소</button><button className="danger" disabled={busy} onClick={deleteTask}>{busy ? '삭제 중…' : '삭제'}</button></div>
    </Modal>}
  </section>;
}
