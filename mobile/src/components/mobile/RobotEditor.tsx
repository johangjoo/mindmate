import { useEffect, useRef, useState } from 'react';
import { AudioLines } from 'lucide-react';
import { useProfileEdit } from './profilePreferences';
import './RobotEditor.css';

function wakeHint(value:string) {
  const name = value.normalize('NFC').trim();
  const compact = name.replace(/\p{Zs}/gu, '');
  if (!/^[가-힣]{2,12}$/.test(compact)) return {phrase:'마인드메이트야', fallback:true};
  const consonant = (compact.charCodeAt(compact.length-1) - 0xac00) % 28;
  return {phrase: name + (consonant ? '아' : '야'), fallback:false};
}

export function replaceRobotName(prompt:string, oldName:string, current:string) {
  if (!current || !oldName || current === oldName) return prompt;
  return (current.includes(oldName) ? prompt.split(current) : [prompt])
    .map(part => part.replaceAll(oldName, () => current)).join(current);
}

export function WakePreview({ name, id }: { name:string; id?:string }) {
  const wake = wakeHint(name);
  return <>
    <div className="wake-hint" id={id}>
      <AudioLines size={18} aria-hidden="true"/>
      <span>호출어 <strong>“{wake.phrase}”</strong></span>
    </div>
    {wake.fallback && <p className="small muted">이름을 호출어로 쓰려면 공백을 제외한 한글 2~12자로 입력하세요.</p>}
  </>;
}

export function RobotEditor({userId, onSaved, refresh, embedded=false, onBusy}:{userId:string; onSaved:()=>void; refresh:number; embedded?:boolean; onBusy?:(busy:boolean)=>void}) {
  const profile = useProfileEdit(userId, true, () => { reset(); onSaved(); });
  const {snapshot, busy, loading, error, saved} = profile;
  const [nameDraft,setName] = useState<string|null>(null);
  const [promptDraft,setPrompt] = useState<string|null>(null);
  const name = nameDraft ?? snapshot?.robot_name ?? '';
  const prompt = promptDraft ?? snapshot?.persona ?? '';
  const oldName = snapshot?.robot_name?.trim() ?? '';
  const current = name.trim();
  const dirty = current !== oldName || prompt.trim() !== (snapshot?.persona ?? '').trim();
  useEffect(() => { onBusy?.(busy); }, [busy, onBusy]);
  const lastRefresh = useRef(refresh);
  // An explicit screen refresh must never overwrite unsaved or in-flight edits.
  useEffect(() => {
    if (refresh === lastRefresh.current) return;
    lastRefresh.current = refresh;
    if (!dirty && !busy && !loading) reload();
  }, [refresh, dirty, busy, loading]);
  const alternative = replaceRobotName(prompt, oldName, current);
  const mentions = alternative !== prompt;
  const valid = !!current && !!prompt.trim() && prompt.length <= 2000 && name.length <= 80;
  function reset() {setName(null);setPrompt(null);}
  function reload() {reset();profile.reload();}
  return <article className={embedded ? 'robot-editor embedded' : 'card robot-editor'}>
    {!embedded && <h2>이름과 말투</h2>}
    {loading && <p role="status" className="muted">불러오는 중…</p>}
    {snapshot && <form onSubmit={e=>{
      e.preventDefault();
      if (dirty && valid && !busy) void profile.save({robot_name:current, persona:prompt.trim()});
    }}>
      <label>로봇 이름<input autoComplete="off" required maxLength={80} disabled={busy} value={name}
        onChange={e=>setName(e.target.value)} aria-describedby="wake-preview"/></label>
      <WakePreview name={current} id="wake-preview"/>
      <div className="row between persona-heading">
        <label htmlFor="robot-persona">대화 지시사항</label>
        <span className="small muted">{prompt.length} / 2000</span>
      </div>
      <textarea id="robot-persona" required rows={7} maxLength={2000} disabled={busy} value={prompt}
        placeholder="예) 존댓말로 짧게 대답해 줘." onChange={e=>setPrompt(e.target.value)}/>
      {mentions && <div className="robot-names">
        <p>지시사항에 이전 이름 ‘{oldName}’이 남아 있습니다.</p>
        <button type="button" disabled={busy || alternative.length>2000} onClick={()=>setPrompt(alternative)}>지시사항의 이름도 변경</button>
      </div>}
      {!snapshot.user_name?.trim() && <p className="small muted">비어 있는 사용자 호칭은 ‘사용자’로 저장됩니다.</p>}
      <p className="small muted">이름과 말투는 다음 대화부터 적용됩니다. 호출어는 업데이트한 노트북 앱에서 확인하세요.</p>
      <div className="robot-save">
        {dirty && <button type="button" disabled={busy} onClick={reset}>취소</button>}
        <button className="primary" disabled={busy || !dirty || !valid}>{busy ? '저장 중…' : '로봇 설정 저장'}</button>
      </div>
      {saved && !dirty && <p className="success" role="status">로봇 설정 저장 완료</p>}
    </form>}
    {error && <div className="error" role="alert"><p>{error}</p>
      <button type="button" disabled={busy} onClick={reload}>최신 로봇 설정 불러오기</button>
    </div>}
  </article>;
}
