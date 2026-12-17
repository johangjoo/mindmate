import { useState } from 'react';
import { UserRound, RefreshCw, LogOut } from 'lucide-react';
import { message } from '../../api';
import type { Capabilities, Profile } from '../../mobile-types';
import { UsageHistory } from './UsageHistory';
import { ProfileEditor } from './ProfileEditor';
import { PushSettings } from './PushSettings';

// This origin is reserved for the APK's bundled WebView.
const isAndroidApp = window.location.origin === 'https://appassets.androidplatform.net';

export function SettingsView({ caps, profile, logout, refreshCapabilities, defaultAvailable, changeAccount }: { caps: Capabilities; profile: Profile; logout: () => Promise<void>; refreshCapabilities: () => void; defaultAvailable: boolean; changeAccount: (credentials?: { userId: string; apiKey: string }) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [changingAccount, setChangingAccount] = useState(false);
  const [nextUserId, setNextUserId] = useState('');
  const [nextApiKey, setNextApiKey] = useState('');
  const switchTo = async (useDefault = false) => {
    setBusy(true); setError('');
    try { await changeAccount(useDefault ? undefined : { userId: nextUserId.trim(), apiKey: nextApiKey.trim() }); setNextApiKey(''); setChangingAccount(false); }
    catch (e) { setError(message(e)); } finally { setBusy(false); }
  };
  return <section>
    <div className="section-heading"><h1>설정</h1><button className="icon-button" aria-label="연결 기능 다시 확인" onClick={refreshCapabilities}><RefreshCw size={20}/></button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="success">{notice}</p>}
    <article className="card">
      <div className="row"><div className="avatar"><UserRound size={24}/></div><div><h2>{profile.userName}</h2></div></div>
      <div className="account-line"><span className="muted">사용자 ID</span><span>{profile.userId}</span></div>
      {caps.profileEdit && <ProfileEditor userId={profile.userId} onSaved={() => { setNotice('프로필 저장 완료'); refreshCapabilities(); }}/>}
      <div className="row wrap"><button disabled={busy} onClick={() => { setChangingAccount(v => !v); setNextUserId(profile.userId); setNextApiKey(''); }}>계정 변경</button>
      {defaultAvailable && <button disabled={busy} onClick={() => void switchTo(true)}>기본 테스트 계정으로 돌아가기</button>}</div>
      {changingAccount && <form onSubmit={e => { e.preventDefault(); void switchTo(); }}>
        <label>변경할 사용자 ID<input autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={128} required value={nextUserId} onChange={e => setNextUserId(e.target.value)}/></label>
        <label>변경할 API 키<input type="password" autoComplete={isAndroidApp ? 'off' : 'current-password'} maxLength={512} required value={nextApiKey} onChange={e => setNextApiKey(e.target.value)}/></label>
        <div className="row wrap"><button type="submit" className="primary" disabled={busy || !nextUserId.trim() || !nextApiKey.trim()}>{busy ? '확인 중…' : '이 계정 적용'}</button><button type="button" disabled={busy} onClick={() => { setChangingAccount(false); setNextApiKey(''); }}>취소</button></div>
      </form>}
      <button disabled={busy} onClick={async () => { setBusy(true); try { await logout(); } catch (e) { setError(message(e)); } finally { setBusy(false); } }}><LogOut size={16}/>계정 연결 해제</button>
    </article>
    {!isAndroidApp && <PushSettings enabled={!!caps.webPush}/>}
    <UsageHistory enabled={!!caps.usage}/>
    {!isAndroidApp && <details className="card"><summary>홈 화면에 추가</summary><p className="muted">iPhone: Safari 공유 메뉴 · Android: 브라우저 메뉴</p><p className="muted">사용 시 서버 연결 필요</p></details>}
  </section>;
}
