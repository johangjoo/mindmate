import { useEffect, useRef, useState } from 'react';
import { Pause, Volume2 } from 'lucide-react';
import { message, request, useResource } from '../../api';
import { ResourceState } from './Common';
import type { Library, Preference, VoicePreferencesData } from './voice-types';

type Group = 'basic' | 'personal';
type Draft = {preference: Preference; expected_version: number};
declare const __VOICE_PREVIEWS__: readonly string[];

type VoiceOption = {id: string; label: string; checked: boolean; previewUrl?: string; select: () => void};

function sameChoice(a: Preference, b: Preference | null) {
  if (a.mode === 'realtime') return b?.mode === 'realtime' && a.voice === b.voice;
  return b?.mode === 'custom' && a.voice_id === b.voice_id && a.revision === b.revision && a.tts_model === b.tts_model;
}

function voiceName(id: string) {
  return id.charAt(0).toUpperCase() + id.slice(1);
}

function VoiceOptions({ name, label, options, synthesize = false }: { name: string; label: string; options: VoiceOption[]; synthesize?: boolean }) {
  const player = useRef<HTMLAudioElement | null>(null);
  const context = useRef<AudioContext | null>(null);
  const bufferSource = useRef<AudioBufferSourceNode | null>(null);
  const pending = useRef<AbortController | null>(null);
  const sample = useRef<{requested: string; source: string; expires: number} | null>(null);
  const [current, setCurrent] = useState<{url: string; phase: 'loading' | 'ready' | 'playing'} | null>(null);
  const [error, setError] = useState('');
  function stop() {
    pending.current?.abort();
    pending.current = null;
    if (bufferSource.current) {
      bufferSource.current.onended = null;
      bufferSource.current.stop();
      bufferSource.current.disconnect();
      bufferSource.current = null;
    }
    if (context.current) {
      void context.current.close().catch(() => {});
      context.current = null;
    }
    const audio = player.current;
    if (!audio) return;
    player.current = null;
    audio.onended = null;
    audio.onerror = null;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
  }
  useEffect(() => () => { stop(); sample.current = null; }, []);
  async function preview(url: string, label: string) {
    stop();
    setError('');
    if (current?.url === url && current.phase !== 'ready') { setCurrent(null); return; }
    const controller = new AbortController();
    pending.current = controller;
    setCurrent({url, phase:'loading'});
    const finish = (failed: boolean) => {
      if (controller.signal.aborted) return;
      stop(); setCurrent(null);
      if (failed) { sample.current = null; setError(label + ' 미리 듣기 실패'); }
    };
    try {
      let source = url;
      const AudioContextType = window.AudioContext ?? (window as Window & {webkitAudioContext?: typeof AudioContext}).webkitAudioContext;
      // Unlock from the tap, before contacting the voice service.
      const audioContext = synthesize && AudioContextType ? new AudioContextType() : null;
      context.current = audioContext;
      if (audioContext?.state === 'suspended') void audioContext.resume().catch(() => {});
      if (synthesize) {
        if (sample.current?.requested !== url || sample.current.expires <= Date.now()) {
          sample.current = null;
          const clip = await request<{url: string; expires_at: number}>(url, {method:'POST', signal:controller.signal});
          if (controller.signal.aborted) return;
          if (!/^\/api\/v1\/voices\/previews\/[a-f0-9]{48}$/.test(clip.url) ||
              !Number.isSafeInteger(clip.expires_at) || clip.expires_at <= Date.now()) { finish(true); return; }
          sample.current = {requested:url, source:clip.url, expires:clip.expires_at};
        }
        source = sample.current.source;
      }
      if (audioContext) {
        // Keep private media requests in the browser's authenticated session.
        const response = await fetch(source, {credentials:'same-origin', cache:'no-store', signal:controller.signal});
        if (response.status === 401) window.dispatchEvent(new Event('mindmate:auth-expired'));
        if (!response.ok) { finish(true); return; }
        const samples = await audioContext.decodeAudioData(await response.arrayBuffer());
        if (controller.signal.aborted) return;
        if (audioContext.state !== 'running') { stop(); setCurrent({url, phase:'ready'}); return; }
        const node = audioContext.createBufferSource();
        node.buffer = samples;
        node.connect(audioContext.destination);
        node.onended = () => finish(false);
        node.start();
        bufferSource.current = node;
        setCurrent({url, phase:'playing'});
        return;
      }
      const audio = new Audio(source);
      player.current = audio;
      audio.onended = () => finish(false);
      audio.onerror = () => finish(true);
      await audio.play();
      if (!controller.signal.aborted) setCurrent({url, phase:'playing'});
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (cause instanceof DOMException && cause.name === 'NotAllowedError') {
        stop(); setCurrent({url, phase:'ready'});
      } else { finish(true); }
    }
  }
  return <>
    <div className="voice-options" role="radiogroup" aria-label={label}>
      {options.map(({id, label, checked, select, previewUrl}) => {
        const phase = current?.url === previewUrl ? current?.phase : undefined;
        return <div className="voice-option" key={id}>
          <label><input type="radio" name={name} checked={checked} onChange={select}/>{label}</label>
          {previewUrl && <button type="button" aria-label={label + (phase === 'loading' ? ' 미리 듣기 취소' : phase === 'playing' ? ' 재생 중지' : phase === 'ready' ? ' 재생' : ' 미리 듣기')}
            onClick={() => void preview(previewUrl, label)}>
            {phase === 'loading' ? '준비 중' : phase === 'ready' ? '재생' : phase === 'playing' ? <Pause size={18}/> : <Volume2 size={18}/>}
          </button>}
        </div>;
      })}
    </div>
    {error && <p role="alert" className="error">{error}</p>}
  </>;
}

export function VoicePicker({ libraryChange, saved, personalPreview }: { libraryChange: number; saved: () => void; personalPreview: boolean }) {
  const [open, setOpen] = useState(false);
  const library = useResource<Library & VoicePreferencesData>(open ? 'voices' : null);
  const [group, setGroup] = useState<Group | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => { if (libraryChange) library.reload(); }, [libraryChange, library.reload]);

  const data = library.data;
  const stored = data?.preference ?? null;
  const selected = draft ? draft.preference : stored;
  const currentGroup = group ?? (selected?.mode === 'realtime' ? 'basic' : selected?.mode === 'custom' ? 'personal' : null);
  const personal = data?.voices.filter(v => v.status === 'ready') ?? [];
  const chosen = draft?.preference;
  const valid = chosen?.mode === 'realtime' ? data?.realtime_voices.includes(chosen.voice) :
    chosen?.mode === 'custom' && personal.some(v => v.voice_id === chosen.voice_id && v.revision === chosen.revision);
  const savedLabel = stored?.mode === 'realtime' ? 'Realtime · ' + voiceName(stored.voice) :
    stored?.mode === 'custom' ? data?.voices.find(v => v.voice_id === stored.voice_id)?.name ?? '개인 목소리' : '목소리 미선택';

  function browse(next: Group) {
    if (currentGroup === next) return;
    setGroup(next); setDraft(null);
    setError(''); setNotice('');
  }
  function choose(preference: Preference) {
    if (!data) return;
    setError(''); setNotice('');
    setDraft(sameChoice(preference, stored) ? null : {preference, expected_version:draft?.expected_version ?? data.version});
  }
  function reload() {
    setDraft(null); setGroup(null); setError(''); setNotice('');
    library.reload();
  }
  async function save() {
    if (!draft || !valid || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError(''); setNotice('');
    try {
      await request('voices/preferences', {method:'PUT', body:draft, signal:controller.signal});
      if (!controller.signal.aborted) {
        setDraft(null); setNotice('목소리 설정 저장 완료'); library.reload(); saved();
      }
    } catch (e) { if (!controller.signal.aborted) setError(message(e)); }
    finally { active.current = null; if (!controller.signal.aborted) setBusy(false); }
  }
  return <article className="card voice-picker"><details open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>목소리 선택</summary>
    {open && <>
      <ResourceState {...library}/>
      {data && <>
        <p className="small muted">현재 설정 · {savedLabel}</p>
        <fieldset disabled={busy} aria-label="목소리 종류">
          <div className="segment">
            <button type="button" aria-pressed={currentGroup === 'basic'} onClick={() => browse('basic')}>기본 목소리</button>
            <button type="button" aria-pressed={currentGroup === 'personal'} onClick={() => browse('personal')}>개인 목소리</button>
          </div>
          {currentGroup === 'basic' && <VoiceOptions name="realtime-voice" label="Realtime 목소리" options={data.realtime_voices.map(voice => ({
            id:voice, label:voiceName(voice), checked:selected?.mode === 'realtime' && selected.voice === voice,
            previewUrl:__VOICE_PREVIEWS__.includes(voice) ? '/voice-previews/' + encodeURIComponent(voice) + '.mp3' : undefined, select:() => choose({mode:'realtime', voice}),
          }))}/>}
          {currentGroup === 'personal' && (personal.length ? <VoiceOptions synthesize name="personal-voice" label="개인 목소리 목록" options={personal.map(v => ({
            id:v.voice_id, label:v.name, checked:selected?.mode === 'custom' && selected.voice_id === v.voice_id && selected.revision === v.revision,
            previewUrl:personalPreview ? 'voices/' + encodeURIComponent(v.voice_id) + '/preview?revision=' + v.revision : undefined,
            select:() => choose({mode:'custom', voice_id:v.voice_id, revision:v.revision, tts_model:'qwen-1.7b'}),
          }))}/> : <p className="small muted">대사 확인을 마친 목소리가 없습니다.</p>)}
        </fieldset>
        {draft && !valid && <p role="alert" className="error">목소리 목록이 변경되었습니다. 다시 선택해 주세요.</p>}
        <button type="button" className="primary wide" disabled={busy || !draft || !valid} onClick={() => void save()}>{busy ? '저장 중…' : '목소리 설정 저장'}</button>
      </>}
      {notice && <p className="success" role="status">{notice}</p>}
      {error && <div role="alert" className="error"><p>{error}</p><button type="button" onClick={reload}>저장된 설정 다시 불러오기</button></div>}
    </>}
  </details></article>;
}
