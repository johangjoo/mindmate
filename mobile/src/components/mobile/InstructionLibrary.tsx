import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, ChevronRight, MessagesSquare, Pencil, Plus } from 'lucide-react';
import { request, RequestError, message } from '../../api';
import { Modal } from './Common';
import { RobotEditor, WakePreview, replaceRobotName } from './RobotEditor';
import { DocumentPicker, DocumentDetails, documentError, encodeDocuments, type Attachments, type DocumentInfo } from './InstructionDocuments';
import './InstructionLibrary.css';

type Input = { robot_name:string; user_name:string; purpose:string; additional:string };
type Draft = Input & { title:string; persona:string };
type Preset = Draft & DocumentInfo & { id:string };
type Profile = { robot_name:string|null; user_name:string|null; persona:string|null; version:string };
type Library = { items:Preset[]; profile:Profile };
type Props = {userId:string; refresh:number; onSaved:()=>void; canEdit?:boolean};

function matches(item: Preset, profile: Profile) {
  return item.robot_name === profile.robot_name && item.user_name === profile.user_name && item.persona === profile.persona;
}

function nextTitle(items:Preset[]) {
  const titles = new Set(items.map(i => i.title));
  let n = 1;
  while (titles.has('지시사항 ' + n)) n++;
  return '지시사항 ' + n;
}

function names(value: Profile|Input) {
  return (value.robot_name || '이름 미설정') + ' · ' + (value.user_name || '사용자');
}

function Failure({error}: {error:string}) {
  return error ? <p className="error" role="alert">{error}</p> : null;
}

// Generation and review stay local until the user saves the edited result.
// The accepted source travels with its own generated text, even after a failed retry.
function Composer({userId, library, fromCurrent, saved, close}: {
  userId:string; library:Library; fromCurrent:boolean; saved:(item:Preset)=>void; close:()=>void;
}) {
  const {profile, items} = library;
  const [input, setInput] = useState<Input>({
    robot_name:profile.robot_name ?? '', user_name:profile.user_name ?? '', purpose:'', additional:'',
  });
  const [title, setTitle] = useState(() => nextTitle(items));
  const [files,setFiles] = useState<File[]>([]);
  const [remember,setRemember] = useState(false);
  const [review, setReview] = useState<(Draft & Attachments)|null>(() => fromCurrent ? {...input, title, persona:profile.persona ?? ''} : null);
  const [editing, setEditing] = useState(!fromCurrent);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController|null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const valid = editing ? !!(input.robot_name.trim() && input.user_name.trim() && input.purpose.trim())
    : !!review && !!title.trim() && !!review.persona.trim() && review.persona.length <= 2000;
  function interview() {
    setInput({
      ...input,
      purpose:input.purpose.trim() ? input.purpose : '면접관 역할로 모의 면접을 진행해 줘.',
      additional:input.additional.trim() ? input.additional
        : '한 번에 한 질문씩 하고 내 답변에 꼬리 질문을 해 줘. 끝나면 잘한 점과 보완할 점을 알려 줘.',
    });
  }
  async function submit() {
    if (!valid || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError('');
    const options = {method:'POST', signal:controller.signal, expectedAccount:userId};
    try {
      if (editing) {
        const body = {robot_name:input.robot_name.trim(), user_name:input.user_name.trim(),
          purpose:input.purpose.trim(), additional:input.additional.trim(),
          ...await encodeDocuments(files,remember)};
        if (controller.signal.aborted) return;
        const { persona } = await request<{persona:string}>('instructions/generate', {...options,body});
        if (controller.signal.aborted) return;
        if (!persona?.trim()) { setError('생성한 내용이 비어 있습니다. 다시 시도하세요.'); return; }
        setReview({...body,title,persona});
        setEditing(false);
      } else if (review) {
        const body = {...review,title:title.trim(),persona:review.persona.trim()};
        const result = await request<Preset>('instructions',{...options,body});
        if (!controller.signal.aborted) saved(result);
      }
    } catch (e) {
      if (controller.signal.aborted) return;
      const withFiles = editing ? files.length : review?.documents?.length;
      if (withFiles && e instanceof RequestError && (e.status === 413 || e.status === 422)) {
        setError(documentError(e));
      } else if (e instanceof RequestError && e.status === 409) {
        setError('같은 지시사항이 이미 저장되어 있거나 연결 계정이 바뀌었습니다. 목록을 확인하세요.');
      } else setError(message(e));
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  const switchPage = () => { setError(''); setEditing(v => !v); };
  return <Modal key={editing ? 'input' : 'review'} title={editing ? '지시사항 만들기' : '지시사항 확인'} close={close} busy={busy}>
    <form className="instruction-form robot-editor" onSubmit={e=>{e.preventDefault(); if (!editing) void submit();}}>
      <fieldset disabled={busy}>
        {editing ? <>
          <div className="instruction-names">
            <label>로봇 이름<input autoComplete="off" required maxLength={80} value={input.robot_name}
              aria-describedby="new-wake" onChange={e=>setInput({...input,robot_name:e.target.value})}/></label>
            <label>사용자 이름<input autoComplete="off" required maxLength={80} value={input.user_name}
              onChange={e=>setInput({...input,user_name:e.target.value})}/></label>
          </div>
          {input.robot_name.trim() && <WakePreview name={input.robot_name} id="new-wake"/>}
          <div className="instruction-role">
            <label htmlFor="role-purpose">로봇의 역할</label>
            <button type="button" disabled={!!input.purpose.trim() && !!input.additional.trim()} onClick={interview}>
              <MessagesSquare size={16} aria-hidden="true"/>면접 연습
            </button>
          </div>
          <textarea id="role-purpose" required maxLength={500} rows={2} value={input.purpose}
            placeholder="예) 하루 일정을 챙기고 고민을 들어 주는 로봇"
            onChange={e=>setInput({...input,purpose:e.target.value})}/>
          <label>추가 지시사항 (선택)<textarea maxLength={1500} rows={3} value={input.additional}
            placeholder="예) 반말로 짧게 말해 줘. 내가 묻기 전엔 성적 얘기는 빼 줘."
            onChange={e=>setInput({...input,additional:e.target.value})}/></label>
          <DocumentPicker files={files} change={next=>{setFiles(next); setError('');}}
            useMemory={remember} toggle={setRemember}/>
          <p className="small muted">{files.length
            ? 'PC 서버가 PDF를 읽고 입력값과 문서 텍스트를 OpenAI로 보냅니다. 민감한 개인정보는 미리 지워 주세요. 저장을 눌러야 검색용 텍스트가 보관되며 PDF 원본은 남지 않습니다.'
            : '입력한 이름 두 개와 역할, 추가 지시사항이 서버를 통해 OpenAI로 전송됩니다.'}</p>
        </> : review && <>
          <p className="instruction-summary">{names(review)}</p>
          <label>지시사항 제목<input required autoComplete="off" maxLength={60} value={title} onChange={e=>setTitle(e.target.value)}/></label>
          <div className="row between persona-heading">
            <label htmlFor="ready-persona">대화 지시사항</label>
            <span className="small muted">{review.persona.length} / 2000</span>
          </div>
          <textarea id="ready-persona" required maxLength={2000} rows={review.documents ? 5 : 9} value={review.persona}
            onChange={e=>setReview({...review,persona:e.target.value})}/>
          <DocumentDetails item={review}/>
          <p className="small muted">{review.documents
            ? '저장 시 PDF를 서버로 다시 보내 검색용 텍스트와 파일명을 지시사항과 함께 보관합니다. PDF 원본은 남지 않습니다.'
            : '입력한 정보와 최종 문장이 계정에 저장됩니다. 적용할 때 이름과 말투가 바뀝니다.'}</p>
        </>}
      </fieldset>
      <Failure error={error}/>
      <div className="robot-save">
        {review && !fromCurrent && <button type="button" disabled={busy} onClick={switchPage}>{editing ? '이전 결과' : '다시 작성'}</button>}
        <button className="primary" type={editing ? 'button' : 'submit'} onClick={editing ? ()=>void submit() : undefined} disabled={busy || !valid}>
          {editing ? (busy ? '생성 중…' : '지시사항 전송') : (busy ? '저장 중…' : '저장')}
        </button>
      </div>
    </form>
  </Modal>;
}

// Keep the original revision with the form, including during refreshes and retries.
type EditPanel = {edit:Preset|null; basis:Library; direct:boolean};
function InstructionEditor({userId, panel, saved, close}: {
  userId:string; panel:EditPanel; saved:(library:Library)=>void; close:(reload:boolean)=>void;
}) {
  const {edit, basis:{profile,items}} = panel;
  const initial = edit ?? profile;
  const [robot,setRobot] = useState(initial.robot_name ?? '');
  const [user,setUser] = useState(initial.user_name?.trim() ? initial.user_name : '사용자');
  const [persona,setPersona] = useState(initial.persona ?? '');
  const [title,setTitle] = useState(edit?.title ?? nextTitle(items));
  const [files,setFiles] = useState<File[]>([]);
  const [stored,setStored] = useState(edit?.documents?.length ? edit : null);
  const [remember,setRemember] = useState(edit?.use_memory === true);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [stale,setStale] = useState(false);
  const active = useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  const archive = items.filter(i=>i.documents?.length);
  const hasDocs = !!stored || !!files.length;
  const changingDocs = !!edit?.documents?.length && stored?.id !== edit.id;
  const oldName = initial.robot_name?.trim() ?? '';
  const alternative = replaceRobotName(persona,oldName,robot.trim());
  // Saving even a text-identical item rotates its document scope on the server.
  const unchanged = (!edit || matches(edit,profile)) && robot.trim()===oldName
    && user.trim()===initial.user_name?.trim() && persona.trim()===initial.persona?.trim()
    && (!edit || title.trim()===edit.title) && !files.length
    && (edit?.documents?.length ? stored?.id===edit.id && remember===edit.use_memory : !stored);
  const valid = !unchanged && !!(robot.trim() && user.trim() && persona.trim() && persona.length<=2000
    && (!(edit || hasDocs) || title.trim()));
  function choose(item:Preset|null) {
    setStored(item);
    setRemember(!!item && item.id === edit?.id && item.use_memory === true);
    setError('');
  }
  async function submit() {
    if (!valid || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError('');
    const options = {expectedAccount:userId,signal:controller.signal};
    const fields = {robot_name:robot.trim(),user_name:user.trim(),persona:persona.trim(),expected_version:profile.version};
    try {
      if (!edit && !hasDocs) {
        const updated = await request<Profile>('profile/preferences',{...options,method:'PATCH',body:fields});
        if (!controller.signal.aborted) saved({profile:updated,items});
        return;
      }
      const body = {...fields,title:title.trim(),source_id:edit?.id ?? null,
        document_source_id:stored?.id ?? null,use_memory:hasDocs && remember,...await encodeDocuments(files,remember)};
      if (controller.signal.aborted) return;
      const result = await request<Library>('instructions/edit',{...options,method:'POST',body});
      if (!controller.signal.aborted) saved(result);
    } catch (e) {
      if (controller.signal.aborted) return;
      if (files.length && e instanceof RequestError && (e.status===413 || e.status===422)) {
        setError(documentError(e));
      } else if (e instanceof RequestError && (e.status===409 || e.status===404)) {
        setStale(true);
        setError('같은 지시사항이 있거나 설정이 바뀌었습니다. 입력한 내용을 복사한 뒤 창을 닫고 목록을 확인하세요.');
      } else setError(message(e));
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <Modal title={panel.direct?'직접 수정':'지시사항 수정'} busy={busy} close={()=>close(stale)}>
    <form className="instruction-form robot-editor" onSubmit={e=>{e.preventDefault();void submit();}}>
      <fieldset disabled={busy}>
        {(edit || hasDocs) && <label>지시사항 제목<input required maxLength={60} value={title} autoComplete="off"
          onChange={e=>setTitle(e.target.value)}/></label>}
        <div className="instruction-names">
          <label>로봇 이름<input required maxLength={80} value={robot} autoComplete="off" aria-describedby="edit-wake"
            onChange={e=>setRobot(e.target.value)}/></label>
          <label>사용자 이름<input required maxLength={80} value={user} autoComplete="off"
            onChange={e=>setUser(e.target.value)}/></label>
        </div>
        {robot.trim() && <WakePreview name={robot} id="edit-wake"/>}
        <div className="row between persona-heading">
          <label htmlFor="edit-persona">대화 지시사항</label>
          <span className="small muted">{persona.length} / 2000</span>
        </div>
        <textarea id="edit-persona" required maxLength={2000} rows={5} value={persona}
          onChange={e=>setPersona(e.target.value)}/>
        {alternative!==persona && <div className="robot-names">
          <p>지시사항에 이전 이름 ‘{oldName}’이 남아 있습니다.</p>
          <button type="button" disabled={alternative.length>2000} onClick={()=>setPersona(alternative)}>지시사항의 이름도 변경</button>
        </div>}
        <DocumentPicker key={stored?.id} files={files} useMemory={remember} toggle={setRemember}
          stored={stored?.documents} removeStored={()=>choose(null)} change={next=>{
            setFiles(next); setError('');
            if (!files.length && next.length) choose(null);
            if (!next.length && edit?.documents?.length) choose(edit);
          }}>
          {!!archive.length && !files.length && <label className="instruction-source">보관함에서 가져오기
            <select value={stored?.id ?? ''} onChange={e=>choose(archive.find(i=>i.id===e.target.value) ?? null)}>
              <option value="">문서 없음</option>
              {archive.map(item=><option key={item.id} value={item.id}>
                {item.id===edit?.id ? '기존 문서 · ' : ''}{item.title} ({item.documents?.length}개)
              </option>)}
            </select>
          </label>}
        </DocumentPicker>
        {!!files.length && <p className="small muted">저장 시 새 PDF의 텍스트를 OpenAI에 전송합니다. 서버에는 검색용 텍스트와 파일명만 남고 원본 PDF는 남지 않습니다.</p>}
        {stored && stored.id!==edit?.id && <p className="small muted">선택한 지시사항의 문서 전체를 복사합니다. 기존 항목은 그대로 유지됩니다.</p>}
        {changingDocs && <p className="notice">{hasDocs
          ? '저장하면 이 지시사항의 기존 문서를 모두 교체합니다.'
          : '저장하면 이 지시사항의 문서를 모두 제거하고 개인 기억 사용이 기본값으로 돌아갑니다.'} 다시 첨부하려면 원본 PDF가 필요합니다.</p>}
        {!hasDocs && !changingDocs && items.some(i=>matches(i,profile) && i.documents?.length) &&
          <p className="notice">적용하면 문서 검색이 해제되고 개인 기억 사용이 기본값으로 돌아갑니다. 이전 지시사항의 문서는 유지됩니다.</p>}
        <p className="small muted">저장한 설정은 다음 대화부터 적용됩니다.</p>
      </fieldset>
      <Failure error={error}/>
      <div className="robot-save"><button className="primary" disabled={busy || !valid}>{busy?'저장 중…':'저장 및 적용'}</button></div>
    </form>
  </Modal>;
}

type Panel = 'new' | 'current' | 'direct' | {item:Preset; deleting:boolean} | EditPanel;
export function InstructionLibrary({userId,refresh,onSaved,canEdit=true}: Props) {
  const [library,setLibrary] = useState<Library|null>(null);
  const [unavailable,setUnavailable] = useState(false);
  const [panel,setPanel] = useState<Panel|null>(null);
  const [loading,setLoading] = useState(true);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const active = useRef<AbortController|null>(null);
  const reload = useCallback(async () => {
    const controller = new AbortController();
    active.current?.abort();
    active.current = controller;
    setLoading(true); setError('');
    try {
      const data = await request<Library>('instructions',{signal:controller.signal,expectedAccount:userId});
      if (!controller.signal.aborted) { setLibrary(data); setUnavailable(false); }
    } catch (e) {
      if (!controller.signal.aborted) {
        if (e instanceof RequestError && e.status === 404) setUnavailable(true);
        else setError(message(e));
      }
    } finally {
      if (!controller.signal.aborted) { active.current = null; setLoading(false); }
    }
  },[userId]);
  useEffect(() => { void reload(); return () => active.current?.abort(); },[reload,refresh]);
  function open(value: Panel|null) {
    setPanel(value); setNotice(''); setError(''); setBusy(false);
  }
  async function commit(item:Preset,deleting:boolean) {
    if (!library || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError('');
    try {
      const result = await request<Library>('instructions/'+item.id+(deleting ? '' : '/apply'), {
        expectedAccount:userId, signal:controller.signal, method:deleting ? 'DELETE' : 'POST',
        body:deleting ? undefined : {expected_version:library.profile.version},
      });
      if (controller.signal.aborted) return;
      setLibrary(result); open(null);
      setNotice(deleting ? '삭제 완료' : '적용 완료 · 다음 대화부터 반영됩니다.');
      if (!deleting) onSaved();
    } catch (e) {
      if (controller.signal.aborted) return;
      if (e instanceof RequestError && (e.status === 409 || e.status === 404)) {
        open(null);
        setNotice('설정이나 목록이 바뀌었습니다. 최신 내용을 확인하세요.');
        void reload(); onSaved();
      } else setError(message(e));
    } finally {
      if (active.current === controller) active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  const profile = library?.profile;
  const selected = panel && typeof panel === 'object' && 'item' in panel ? panel.item : null;
  const deleting = !!panel && typeof panel === 'object' && 'item' in panel && panel.deleting;
  const current = library?.items.find(item=>matches(item,library.profile));
  const legacyDocuments = !canEdit && !!current?.documents?.length;
  const canSave = !current && profile?.robot_name?.trim() && profile.user_name?.trim() && profile.persona?.trim();
  if (unavailable) return <RobotEditor userId={userId} refresh={refresh} onSaved={onSaved}/>;
  return <article className="card instruction-library robot-editor">
    <h2>대화 지시사항</h2>
    {loading && <p className="muted" role="status">불러오는 중…</p>}
    {error && !panel && <div><Failure error={error}/><button onClick={()=>void reload()}>다시 시도</button></div>}
    {notice && !panel && <p className="success" role="status">{notice}</p>}
    {panel && typeof panel==='object' && 'edit' in panel && <InstructionEditor userId={userId} panel={panel}
      close={stale=>{open(null); if (stale) void reload();}} saved={result=>{
        setLibrary(result); open(null); setNotice('저장 및 적용 완료 · 다음 대화부터 반영됩니다.'); onSaved();
      }}/>}
    {library && profile && !loading && (!error || panel) && <>
      <div className="instruction-active">
        <div className="row between">
          <div className="instruction-summary">{names(profile)}</div>
          <button disabled={legacyDocuments} onClick={()=>open(canEdit ? {edit:current ?? null,basis:library,direct:true} : 'direct')}><Pencil size={15}/>직접 수정</button>
        </div>
        {legacyDocuments && <p className="notice">PDF가 연결된 지시사항을 수정하려면 서버를 업데이트하세요.</p>}
        {profile.robot_name && <WakePreview name={profile.robot_name}/>}
        {current && <DocumentDetails item={current}/>}
        {profile.persona && <details>
          <summary>현재 지시사항 보기</summary>
          <p className="instruction-text">{profile.persona}</p>
          {canSave && <button onClick={()=>open('current')}>현재 설정 보관</button>}
        </details>}
      </div>
      <button className="primary wide" onClick={()=>open('new')}><Plus size={18}/>지시사항 만들기</button>
      {!!library.items.length && <>
        <h3>저장한 지시사항 <span className="muted">{library.items.length}</span></h3>
        <div className="instruction-list">
          {library.items.map(item => <button key={item.id} onClick={()=>open({item,deleting:false})}>
            <span>{item.title}<small>{names(item)}{item.documents?.length ? ' · PDF '+item.documents.length+'개' : ''}</small></span>
            {matches(item,profile) && <span className="instruction-check"><Check size={15}/>적용 중</span>}
            <ChevronRight size={18} aria-hidden="true"/>
          </button>)}
        </div>
      </>}
      {(panel === 'new' || panel === 'current') &&
        <Composer library={library} userId={userId} fromCurrent={panel==='current'} close={()=>open(null)} saved={item=>{
          setLibrary({...library,items:[item,...library.items.filter(i=>i.id!==item.id)]});
          open({item,deleting:false}); setNotice('저장 완료');
        }}/>}
      {panel === 'direct' && <Modal title="직접 수정" close={()=>open(null)} busy={busy}>
        <RobotEditor embedded userId={userId} onBusy={setBusy} refresh={refresh} onSaved={()=>{
          open(null); setNotice('로봇 설정 저장 완료'); void reload(); onSaved();
        }}/>
      </Modal>}
      {selected && <Modal title={deleting ? '지시사항 삭제' : '지시사항 상세'} close={()=>open(null)} busy={busy}>
        {notice && <p className="success" role="status">{notice}</p>}
        <h3>{selected.title}</h3>
        {deleting ? <p>{selected.documents?.length
          ? '지시사항과 검색용 문서 '+selected.documents.length+'개를 함께 삭제할까요?'
          : '계정에서 이 지시사항을 삭제할까요?'}</p> : <>
          <p className="instruction-summary">{names(selected)}</p>
          <WakePreview name={selected.robot_name}/>
          <p className="instruction-text">{selected.persona}</p>
          <DocumentDetails item={selected}/>
          {selected.purpose && <details>
            <summary>입력 내용</summary>
            <p className="instruction-text">{selected.purpose}</p>
            {selected.additional && <p className="instruction-text">{selected.additional}</p>}
          </details>}
          {matches(selected,profile) ? <span className="pill">적용 중</span>
            : <p className="muted small">적용하면 로봇 이름, 사용자 이름, 대화 지시사항이 바뀝니다.
              {!!current?.documents?.length && (selected.documents?.length
                ? ' 다음 대화부터 새로 선택한 문서만 검색합니다.'
                : ' 문서 검색이 해제되고 개인 기억 사용이 기본값으로 돌아갑니다.')}</p>}
        </>}
        <Failure error={error}/>
        <div className="robot-save">
          {deleting ? <>
            <button disabled={busy} onClick={()=>open({item:selected,deleting:false})}>취소</button>
            <button className="danger" disabled={busy} onClick={()=>void commit(selected,true)}>{busy?'삭제 중…':'삭제'}</button>
          </> : <>
            {!matches(selected,profile) && <button className="danger-text" disabled={busy} onClick={()=>open({item:selected,deleting:true})}>삭제</button>}
            {canEdit && <button disabled={busy} onClick={()=>open({edit:selected,basis:library,direct:false})}><Pencil size={15}/>수정</button>}
            {!matches(selected,profile) && <button className="primary" disabled={busy} onClick={()=>void commit(selected,false)}>{busy?'적용 중…':'적용'}</button>}
          </>}
        </div>
      </Modal>}
    </>}
  </article>;
}
