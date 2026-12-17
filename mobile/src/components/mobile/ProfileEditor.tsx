import { useState } from 'react';
import { Modal } from './Common';
import { useProfileEdit } from './profilePreferences';

export function ProfileEditor({ userId, onSaved }: { userId:string; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string|null>(null);
  const {snapshot, loading, busy, error, save, reload} = useProfileEdit(userId, open, () => {
    setOpen(false); onSaved();
  });
  const name = draft ?? snapshot?.user_name ?? '';
  const needsRobot = snapshot && (!snapshot.robot_name?.trim() || !snapshot.persona?.trim());
  return <>
    <button onClick={() => { setDraft(null); setOpen(true); }}>프로필 수정</button>
    {open && <Modal title="프로필 수정" close={() => setOpen(false)} busy={busy}>
      {loading && <p role="status">불러오는 중…</p>}
      {snapshot && <form onSubmit={e => {
        e.preventDefault();
        if (!needsRobot && name.trim()) void save({ user_name: name.trim() });
      }}>
        <label>사용자 호칭<input required maxLength={80} disabled={busy} value={name} onChange={e=>setDraft(e.target.value)}/></label>
        {name.trim() !== (snapshot.user_name ?? '').trim() &&
          <p className="muted small">검색용 문서 사용 중에 호칭을 바꾸면 문서 검색이 해제되고 개인 기억 사용이 기본값으로 돌아갑니다. 문서는 보관함에 남습니다.</p>}
        {needsRobot && <p className="notice">로봇 관리에서 이름과 대화 지시사항을 먼저 저장하세요.</p>}
        <div className="row end"><button type="button" disabled={busy} onClick={() => setOpen(false)}>취소</button>
          <button className="primary" disabled={busy || !name.trim() || !!needsRobot}>{busy ? '저장 중…' : '저장'}</button></div>
      </form>}
      {error && <div role="alert" className="error"><p>{error}</p><button type="button" onClick={() => { setDraft(null); reload(); }}>최신 프로필 불러오기</button></div>}
    </Modal>}
  </>;
}
