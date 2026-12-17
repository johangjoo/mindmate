import { useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { useResource, request, message } from '../../api';
import type { Capabilities, Device, Profile, ProactiveSettings } from '../../mobile-types';
import { timestamp, tomorrowInZone } from '../../utils/dates';
import { Modal, ResourceState } from './Common';
import { WeeklySchedule } from './WeeklySchedule';
import { RobotEditor } from './RobotEditor';
import { InstructionLibrary } from './InstructionLibrary';
import { ResponseLanguage } from './ResponseLanguage';
import { ExhibitionReminders } from './ExhibitionReminders';
import { FrequencyPicker } from './FrequencyPicker';
import { VoiceLibrary } from './VoiceLibrary';
import { VoicePicker } from './VoicePicker';
import { AvatarSettings } from './AvatarSettings';
import { emptyWeek, normalizeSettings, withWeek } from '../../utils/schedule';

type Props = { caps: Capabilities; profile: Profile; refreshCapabilities: () => void };

export function RobotView({ caps, profile, refreshCapabilities }: Props) {
  const [profileRefresh,setProfileRefresh] = useState(0);
  const device = useResource<Device>(caps.device ? 'device' : null);
  const settings = useResource<ProactiveSettings>(caps.settings ? 'settings' : null);
  const [draft, setDraft] = useState<ProactiveSettings | null>(null);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [unlink, setUnlink] = useState(false);
  const [voiceLibraryChange, setVoiceLibraryChange] = useState(0);
  const [voiceSelectionChange, setVoiceSelectionChange] = useState(0);
  useEffect(() => { if (settings.data) setDraft(normalizeSettings(settings.data)); }, [settings.data]);
  useEffect(() => {
    if (!caps.device) return;
    const timer = setInterval(device.reload, 30000);
    return () => clearInterval(timer);
  }, [caps.device, device.reload]);
  async function mutate(path: string, method: string, body?: unknown) {
    setBusy(true); setError(''); setNotice('');
    try {
      await request(path, { method, body });
      // Server persistence and device acknowledgement are separate states.
      setNotice(path === 'settings' ? '서버 저장 완료 · 로봇 반영 상태 별도 확인' : '연결 정보 갱신 완료');
      setUnlink(false); setCode(''); device.reload(); settings.reload();
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  const applied = draft && device.data?.applied_settings_version !== null && device.data?.applied_settings_version !== undefined
    ? device.data.applied_settings_version : settings.data?.applied_settings_version;
  const dirty = !!draft && !!settings.data && JSON.stringify(draft) !== JSON.stringify(normalizeSettings(settings.data));
  const deviceVersion = device.data?.applied_settings_version;
  const serverVersion = settings.data?.settings_version;
  const lastDeviceRevision = useRef<number | null>(null);
  useEffect(() => {
    if (!dirty && !busy && typeof deviceVersion === 'number' &&
        typeof serverVersion === 'number' && deviceVersion > serverVersion && lastDeviceRevision.current !== deviceVersion) {
      lastDeviceRevision.current = deviceVersion;
      settings.reload();
    }
  }, [deviceVersion, serverVersion, dirty, busy, settings.reload]);
  return <section>
    <div className="section-heading"><h1>로봇 관리</h1><button className="icon-button" aria-label="로봇 설정 새로고침" onClick={() => { setProfileRefresh(v=>v+1); refreshCapabilities(); device.reload(); if(!dirty && !busy) settings.reload(); }}><RefreshCw size={20}/></button></div>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="success">{notice}</p>}
    {caps.instructions
      ? <InstructionLibrary key={profile.userId} userId={profile.userId} onSaved={refreshCapabilities}
          refresh={profileRefresh} canEdit={caps.instructionEdit !== false}/>
      : caps.profileEdit && <RobotEditor key={profile.userId} userId={profile.userId} onSaved={refreshCapabilities} refresh={profileRefresh}/>}
    {caps.responseLanguage && <ResponseLanguage key={`language:${profile.userId}`} userId={profile.userId}/>}
    {caps.voices && caps.voiceSettings && <VoicePicker personalPreview={!!caps.personalVoicePreview}
      libraryChange={voiceLibraryChange} saved={() => setVoiceSelectionChange(v => v + 1)}/>}
    {caps.voices && <VoiceLibrary selectionChange={voiceSelectionChange} libraryChanged={() => setVoiceLibraryChange(v => v + 1)}/>}
    {caps.avatars && <AvatarSettings key={`avatar:${profile.userId}`}/>}
    <article className="card">
      <h2>먼저 말 걸기</h2>
      {!caps.settings ? <p className="muted">설정 연결 준비 중</p> : <>
        <ResourceState {...settings}/>
        {!settings.data && !settings.loading && !settings.error && <p>저장된 시간표가 없습니다.</p>}
        {draft && !settings.loading && !settings.error && <form onSubmit={e => { e.preventDefault(); void mutate('settings', 'PUT', draft); }}>
          <p className="pill">{Number.isInteger(applied) && Number.isInteger(settings.data?.settings_version) && applied === settings.data?.settings_version ? '시간표 적용 완료' : '시간표 적용 대기'}</p>
          {dirty && <p role="status" className="notice">저장하지 않은 변경 있음</p>}
          <fieldset disabled={busy} className="schedule-fieldset">
          <label className="check"><input type="checkbox" checked={draft.enabled} onChange={e => setDraft({ ...draft, enabled: e.target.checked })}/>먼저 말 걸기 사용</label>
          {draft.proactive_frequency && <FrequencyPicker value={draft.proactive_frequency}
            onChange={value => setDraft({ ...draft, proactive_frequency: value })}/>}
          {!draft.enabled && <p className="small muted">먼저 말 걸기 꺼짐</p>}
          {caps.webPush && <p className="small muted">시간을 정하지 않은 일정은 당일 첫 허용 시간에 푸시 알림</p>}
          <label>시간대<input value={draft.timezone} placeholder="Asia/Seoul" onChange={e => setDraft({ ...draft, timezone: e.target.value })}/></label>
          {draft.weekly_schedule ? <WeeklySchedule week={draft.weekly_schedule} disabled={busy} onChange={week => setDraft(withWeek(draft, week))}/> : <div className="notice"><div><p>기존 설정: 분 단위. 새 시간표로 전환 시 시간 선택 초기화. 저장 전까지 기존 설정 유지.</p><button type="button" onClick={() => setDraft(withWeek(draft, emptyWeek()))}>1시간 단위 시간표로 새로 설정</button></div></div>}
          {!draft.windows.length && <p className="small muted">허용 시간 없음</p>}
          {draft.pause_until && <p className="small">일시정지 종료: {timestamp(draft.pause_until)}</p>}
          <div className="row wrap">
            <button type="button" disabled={busy} onClick={() => { try { setDraft({ ...draft, pause_until: tomorrowInZone(draft.timezone) }); } catch { setError('시간대 확인 필요 (예: Asia/Seoul)'); } }}>오늘 잠시 끄기</button>
            <button type="button" disabled={busy || !draft.pause_until} onClick={() => setDraft({ ...draft, pause_until: null })}>일시정지 해제</button>
          </div>
          </fieldset>
          <div className="schedule-save row wrap"><button className="primary" disabled={busy}>{busy ? '저장 중…' : '설정 저장'}</button><button type="button" disabled={busy} onClick={() => { setNotice(''); setError(''); settings.reload(); }}>저장된 설정 불러오기</button></div>
        </form>}
      </>}
    </article>
    {caps.exhibitionReminders && <ExhibitionReminders/>}
    <article className="card">
      <h2>내 로봇</h2>
      {!caps.device ? <p className="muted">로봇 연결 준비 중</p> : <>
        <ResourceState {...device}/>
        {device.data ? <><div className="row between"><h3>{device.data.name}</h3><span className="pill">{device.data.online ? '온라인' : '오프라인'}</span></div><p className="small">마지막 통신: {timestamp(device.data.last_seen_at)}</p>{caps.pair && <button disabled={busy} onClick={() => setUnlink(true)}>로봇 연결 해제</button>}</> : !device.loading && !device.error && <p>연결된 로봇이 없습니다.</p>}
      </>}
      {caps.pair && !device.data && !device.loading && !device.error && <form onSubmit={e => { e.preventDefault(); void mutate('device/pair', 'POST', { code }); }}><label>로봇에 표시된 일회용 연결 코드<input value={code} autoComplete="off" maxLength={128} onChange={e => setCode(e.target.value)}/></label><button className="primary" disabled={busy || !code.trim()}>로봇 연결</button></form>}
    </article>
    {unlink && <Modal title="로봇 연결 해제" close={() => setUnlink(false)} busy={busy}><p>이 계정과 로봇의 연결을 해제합니다.</p><button className="danger" disabled={busy} onClick={() => void mutate('device', 'DELETE', { confirm: true, revision: device.data?.revision })}>연결 해제</button></Modal>}
  </section>;
}
