import { useCallback, useEffect, useRef, useState } from 'react';
import { message, request } from '../../api';
import type { AvatarFrame, AvatarLibrary, AvatarRecord, AvatarSelection } from '../../mobile-types';
import { Modal } from './Common';
import { MediaFileButton } from './MediaFileButton';

const frames: AvatarFrame[] = ['idle', 'talk_1', 'talk_2'];
const frameNames = { idle: '대기', talk_1: '말하기 1', talk_2: '말하기 2' };
const maxBytes = 10 * 1024 * 1024;
function newUploadKey() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  // LAN HTTP has getRandomValues, but randomUUID is restricted to secure contexts.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0,8), hex.slice(8,12), hex.slice(12,16), hex.slice(16,20), hex.slice(20)].join('-');
}
const generationErrors: Record<string, string> = {
  image_service_not_configured: '이미지 생성 서버 설정이 필요합니다.',
  image_request_rejected: '사진 생성 요청이 거절되었습니다. 사진과 요청 조건을 확인하세요.',
  image_service_auth_failed: '이미지 생성 서버 인증에 실패했습니다. 서버 설정 확인이 필요합니다.',
  image_service_access_denied: '이미지 생성 권한이 없습니다. 서버 계정 확인이 필요합니다.',
  image_service_rate_limited: '이미지 생성 한도에 도달했습니다. 사용 한도와 서버 상태를 확인하세요.',
  image_service_rejected: '이미지 생성 서비스 연결 실패 · 서버 상태 확인 필요',
  generation_interrupted: '생성이 중단되었습니다. 일부 생성 비용이 발생했을 수 있습니다.',
  generation_timeout: '생성 시간이 초과되었습니다. 일부 생성 비용이 발생했을 수 있습니다.',
  invalid_image_response: '생성한 이미지를 읽지 못했습니다. 서버 상태 확인이 필요합니다.',
  image_response_too_large: '생성한 이미지가 처리 한도를 초과했습니다.',
};
const busyStatus = (avatar: AvatarRecord) => avatar.status === 'queued' || avatar.status === 'generating';
// Never use a URL from the API as an image source. These routes require the current cookie.
const imageUrl = (avatar: AvatarRecord, frame: AvatarFrame) => /^[0-9a-f]{32}$/.test(avatar.avatar_id)
  ? '/api/v1/avatars/' + avatar.avatar_id + '/assets/' + frame + '.png?revision=' + avatar.revision : '';
type Selected = { selection: AvatarSelection | null; selection_version: number };

function AvatarImages({ avatar, preview, talkFrame }: { avatar: AvatarRecord; preview: { talking: boolean } | null; talkFrame: AvatarFrame }) {
  const [images, setImages] = useState<Partial<Record<AvatarFrame, string>>>({});
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const urls: string[] = [];
    setImages({}); setFailed(false);
    void Promise.all(frames.map(async frame => {
      const response = await fetch(imageUrl(avatar, frame), { credentials: 'same-origin', cache: 'no-store', signal: controller.signal });
      if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== 'image/png') throw new Error('Image unavailable');
      const blob = await response.blob();
      if (controller.signal.aborted || !blob.size || blob.size > maxBytes) throw new Error('Image unavailable');
      const url = URL.createObjectURL(blob); urls.push(url);
      return [frame, url] as const;
    })).then(values => { if (!controller.signal.aborted) setImages(Object.fromEntries(values)); })
      .catch(() => {
        if (!controller.signal.aborted) { setFailed(true); controller.abort(); }
        urls.splice(0).forEach(url => URL.revokeObjectURL(url));
      });
    return () => { controller.abort(); urls.forEach(url => URL.revokeObjectURL(url)); };
  }, [avatar.avatar_id, avatar.revision, retry]);
  if (failed) return <div className="error"><p>캐릭터 이미지 연결 실패</p><button onClick={() => setRetry(v => v + 1)}>이미지 다시 읽기</button></div>;
  if (frames.some(frame => !images[frame])) return <p role="status">이미지 불러오는 중…</p>;
  return <>
    <div className="avatar-frames">{frames.map(frame => <figure key={frame}>
      <img src={images[frame]} alt={avatar.name + ' ' + frameNames[frame]} width={768} height={768}/><figcaption>{frameNames[frame]}</figcaption>
    </figure>)}</div>
    {preview && <div className="avatar-stage"><img src={images[preview.talking ? talkFrame : 'idle']} width={768} height={768} alt={avatar.name + ' 동작 미리보기'}/><p className="small muted" role="status">{preview.talking ? '말하기 미리보기 · 음성 없음' : '대기 미리보기'}</p></div>}
  </>;
}

export function AvatarSettings() {
  const [open, setOpen] = useState(false);
  return <article className="card"><details open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>캐릭터</summary>{open && <AvatarList/>}
  </details></article>;
}

function AvatarList() {
  const [library, setLibrary] = useState<AvatarLibrary | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [readError, setReadError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState<AvatarRecord | null>(null);
  const [preview, setPreview] = useState<{ id: string; talking: boolean } | null>(null);
  const [talkFrame, setTalkFrame] = useState<AvatarFrame>('talk_1');
  const uploadKey = useRef<string | null>(null);
  const active = useRef<AbortController | null>(null);
  const read = useRef<AbortController | null>(null);
  const reload = useCallback(() => { read.current?.abort(); setRefresh(v => v + 1); }, []);
  useEffect(() => {
    const controller = new AbortController(); read.current = controller;
    setLoading(true); setReadError('');
    request<AvatarLibrary>('avatars', { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setLibrary(value);
    }).catch(e => { if (!controller.signal.aborted) setReadError(message(e)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [refresh]);
  useEffect(() => () => { active.current?.abort(); read.current?.abort(); }, []);
  const pending = !!library?.avatars.some(busyStatus);
  useEffect(() => {
    if (!pending || busy || loading || readError) return;
    const timer = setTimeout(reload, 2000);
    return () => clearTimeout(timer);
  }, [pending, busy, loading, readError, reload]);
  useEffect(() => {
    setTalkFrame('talk_1');
    if (!preview?.talking) return;
    const timer = setInterval(() => setTalkFrame(v => v === 'talk_1' ? 'talk_2' : 'talk_1'), 400);
    return () => clearInterval(timer);
  }, [preview]);

  async function act<T>(run: (signal: AbortSignal) => Promise<T>, saved: (value: T) => void) {
    if (active.current) return;
    const controller = new AbortController(); active.current = controller;
    read.current?.abort(); setBusy(true); setError(''); setNotice('');
    try {
      const value = await run(controller.signal);
      if (!controller.signal.aborted) saved(value);
    } catch (e) { if (!controller.signal.aborted) setError(message(e)); }
    finally {
      if (active.current === controller) active.current = null;
      if (!controller.signal.aborted) { setBusy(false); reload(); }
    }
  }
  function chooseFile(value: File) {
    setError(''); setNotice(''); uploadKey.current = null;
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(value.type) || !value.size || value.size > Math.min(library?.limits.max_bytes ?? maxBytes, maxBytes)) {
      setFile(null);
      setError('JPG·PNG·WebP 사진을 10MB 이하로 선택하세요. HEIC는 지원하지 않습니다.');
      return;
    }
    setFile(value);
  }
  function generate() {
    if (!file || !name.trim() || !library || busy || library.avatars.length >= library.limits.max_avatars) return;
    // Reuse the key after a connection failure: retrying must not create another paid job.
    uploadKey.current ??= newUploadKey();
    void act(signal => request<{ avatar: AvatarRecord }>('avatars?name=' + encodeURIComponent(name.trim()), {
      method: 'POST', body: file, contentType: file.type, idempotencyKey: uploadKey.current!, signal,
    }), ({ avatar }) => {
      setLibrary(v => v ? { ...v, avatars: [...v.avatars.filter(a => a.avatar_id !== avatar.avatar_id), avatar] } : v);
      setFile(null); setName(''); uploadKey.current = null;
      setNotice('생성 요청 완료');
    });
  }
  function select(avatar_id: string | null) {
    if (!library) return;
    void act(signal => request<Selected>('avatars/selection', { method: 'PUT', signal,
      body: { avatar_id, selection_version: library.selection_version } }), selected => {
      setLibrary(v => v ? { ...v, ...selected } : v);
      setNotice('서버 저장 완료 · 로봇 연결 후 반영');
    });
  }
  const selected = library?.selection?.avatar_id;
  const errors = <>{error && <p className="error" role="alert">{error}</p>}</>;
  return <div className="avatar-settings">
    <div className="row between wrap"><button disabled={busy || loading} onClick={reload}>캐릭터 새로고침</button>
      <button disabled={busy || loading || !!readError || !selected} onClick={() => select(null)}>기본 캐릭터로 복귀</button></div>
    {loading && !library && <p role="status">불러오는 중…</p>}
    {readError && <p role="alert" className="error">{readError}</p>}
    {library && <>
      <p className="small muted">{selected ? '사용자 캐릭터 선택됨' : '기본 캐릭터 선택됨'} · {library.avatars.length}/{library.limits.max_avatars}개</p>
      <form className="avatar-upload" onSubmit={e => { e.preventDefault(); generate(); }}>
        <MediaFileButton kind="photo" file={file} disabled={busy} onSelect={chooseFile}/>
        <p className="small muted">JPG·PNG·WebP · 최대 10MB · HEIC 미지원</p>
        <label>캐릭터 이름<input maxLength={80} value={name} disabled={busy} onChange={e => { setName(e.target.value); uploadKey.current = null; }}/></label>
        <p className="small">사진이 OpenAI로 전송되며 생성 비용이 발생합니다.</p>
        <button className="primary" disabled={busy || loading || !!readError || !file || !name.trim() || library.avatars.length >= library.limits.max_avatars}>{busy ? '처리 중…' : '캐릭터 생성'}</button>
      </form>
      {pending && <p className="small muted" role="status">생성에는 수분이 걸릴 수 있습니다. 완료 전까지 현재 캐릭터를 유지합니다.</p>}
      {library.avatars.map(avatar => {
        const isSelected = selected === avatar.avatar_id;
        const isPreview = preview?.id === avatar.avatar_id;
        return <section className="usage-entry avatar-entry" key={avatar.avatar_id} aria-label={'캐릭터 ' + avatar.name}>
          <div className="row between wrap"><strong>{avatar.name}</strong><span className="pill">{isSelected ? '선택됨' : avatar.status === 'ready' ? '생성 완료' : avatar.status === 'queued' ? '생성 대기' : avatar.status === 'error' ? '생성 실패' : '생성 중'}</span></div>
          {busyStatus(avatar) && <><p role="status">{avatar.status === 'queued' ? '생성 대기' : '생성 중'} · {avatar.progress}/3 완료</p><progress aria-label={avatar.name + ' 생성 진행률'} max={3} value={avatar.progress}/></>}
          {avatar.status === 'error' && <p className="error">{generationErrors[avatar.error ?? ''] ?? '생성 실패 · 기존 캐릭터 유지'}</p>}
          {avatar.status === 'ready' && <>
            <AvatarImages avatar={avatar} preview={isPreview ? preview : null} talkFrame={talkFrame}/>
            <div className="row wrap"><button aria-pressed={isPreview && !preview.talking} onClick={() => setPreview({ id: avatar.avatar_id, talking: false })}>대기 미리보기</button>
              <button aria-pressed={isPreview && preview.talking} onClick={() => setPreview({ id: avatar.avatar_id, talking: true })}>말하기 미리보기</button>
              {isPreview && <button onClick={() => setPreview(null)}>미리보기 닫기</button>}</div>
            <button className="primary" disabled={busy || loading || !!readError || isSelected} onClick={() => select(avatar.avatar_id)}>로봇에 적용</button>
          </>}
          {!busyStatus(avatar) && <button className="danger-text" disabled={busy} onClick={() => { setError(''); setRemoving(avatar); }}>삭제</button>}
        </section>;
      })}
      {library.avatars.length === 0 && <p className="muted">등록된 캐릭터가 없습니다.</p>}
    </>}
    {!removing && errors}
    {notice && <p role="status" className="success">{notice}</p>}
    {removing && <Modal title="캐릭터 삭제" close={() => setRemoving(null)} busy={busy}>
      <p>{removing.name}</p><p className="small muted">생성한 이미지 3장을 삭제합니다.{selected === removing.avatar_id ? ' 적용 중인 캐릭터를 삭제하면 기본 캐릭터로 돌아갑니다.' : ''}</p>
      {errors}<div className="row end"><button disabled={busy} onClick={() => setRemoving(null)}>취소</button><button className="danger" disabled={busy} onClick={() => {
        const id = removing.avatar_id;
        void act(signal => request<Selected>('avatars/' + id, { method: 'DELETE', signal }), value => {
          setLibrary(v => v ? { ...v, ...value, avatars: v.avatars.filter(a => a.avatar_id !== id) } : v);
          setRemoving(null); if (preview?.id === id) setPreview(null); setNotice('캐릭터 삭제 완료');
        });
      }}>삭제</button></div>
    </Modal>}
  </div>;
}
