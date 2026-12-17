import { useEffect, useRef, useState } from 'react';
import { message, request } from '../../api';
import { Modal } from './Common';
import { MediaFileButton } from './MediaFileButton';

declare global {
  interface Window {
    mindMateRecorder?: {start(signal: AbortSignal, started: () => void): Promise<Blob>; stop(): void};
  }
}

const maxBytes = 10 * 1024 * 1024;
const validType = /^(audio\/(wav|x-wav|wave|webm|mpeg|mp3|mp4|x-m4a)|video\/(webm|mp4))$/i;

export function VoiceCapture({ close, uploaded }: { close: () => void; uploaded: () => void }) {
  const [typedName, setName] = useState<string | null>(null);
  const [clip, setClip] = useState<Blob | null>(null);
  const file = clip instanceof File ? clip : null;
  const name = typedName ?? file?.name.replace(/\.[^.]+$/, '').slice(0, 80) ?? '';
  const [preview, setPreview] = useState('');
  const [error, setError] = useState('');
  const [uploading, setUploading] = useState(false);
  const [capture, setCapture] = useState<'idle' | 'asking' | 'recording' | 'stopping'>('idle');
  const [seconds, setSeconds] = useState(0);
  const life = useRef<AbortController | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const interval = useRef<number | undefined>(undefined);
  const timeout = useRef<number | undefined>(undefined);
  function release() {
    window.clearInterval(interval.current);
    window.clearTimeout(timeout.current);
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
  }
  useEffect(() => {
    const controller = new AbortController();
    life.current = controller;
    return () => {
      controller.abort();
      if (recorder.current?.state === 'recording') recorder.current.stop();
      release();
    };
  }, []);
  useEffect(() => {
    if (!clip) { setPreview(''); return; }
    const url = URL.createObjectURL(clip);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [clip]);

  function chooseFile(file: File) {
    setError(''); setClip(null);
    if (!file.size || file.size > maxBytes) { setError('비어 있지 않은 10MiB 이하 파일을 선택하세요.'); return; }
    if (!validType.test(file.type.split(';')[0]) && !/\.(wav|webm|mp3|m4a)$/i.test(file.name)) {
      setError('WAV, WebM, MP3, M4A 파일을 선택하세요.'); return;
    }
    setClip(file);
    if (!name.trim()) setName(null);
  }
  async function beginRecording() {
    if (capture !== 'idle' || uploading) return;
    const signal = life.current!.signal;
    if (window.mindMateRecorder) {
      setError(''); setCapture('asking');
      try {
        const wav = await window.mindMateRecorder.start(signal, () => {
          if (signal.aborted) return;
          const started = performance.now();
          setClip(null); setSeconds(0); setCapture('recording');
          interval.current = window.setInterval(() => setSeconds(Math.floor((performance.now() - started) / 1000)), 250);
        });
        if (!signal.aborted) setClip(wav);
      } catch (err) {
        if (!signal.aborted) setError(err instanceof Error ? err.message : '녹음 실패');
      } finally {
        if (!signal.aborted) { release(); setCapture('idle'); }
      }
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setError('녹음에는 HTTPS와 마이크를 지원하는 브라우저가 필요합니다. 파일도 등록할 수 있습니다.'); return;
    }
    setError(''); setCapture('asking');
    try {
      const media = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (signal.aborted) { media.getTracks().forEach(track => track.stop()); return; }
      stream.current = media;
      const type = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm'].find(mime => MediaRecorder.isTypeSupported(mime));
      const recording = new MediaRecorder(media, type ? { mimeType: type } : undefined);
      const parts: Blob[] = [];
      let bytes = 0, failed = false;
      const started = performance.now();
      recorder.current = recording;
      recording.ondataavailable = e => {
        if (failed || signal.aborted) return;
        bytes += e.data.size;
        if (bytes <= maxBytes) { parts.push(e.data); return; }
        failed = true; setError('녹음 크기가 10MiB를 초과했습니다.');
        if (recording.state === 'recording') recording.stop();
      };
      recording.onerror = () => {
        failed = true; release();
        if (!signal.aborted) { setError('녹음 실패 · 마이크 연결을 확인하세요.'); setCapture('idle'); }
      };
      recording.onstop = () => {
        release(); recorder.current = null;
        if (signal.aborted) return;
        setCapture('idle');
        if (failed) return;
        if (performance.now() - started < 3000 || !bytes) { setError('3초 이상 녹음하세요.'); return; }
        setClip(new Blob(parts, { type: recording.mimeType || type }));
      };
      recording.start(250); setClip(null); setSeconds(0); setCapture('recording');
      interval.current = window.setInterval(() => setSeconds(Math.floor((performance.now() - started) / 1000)), 250);
      // Leave room for the encoder's final audio packet under the server's 30-second limit.
      timeout.current = window.setTimeout(() => { if (recording.state === 'recording') recording.stop(); }, 29500);
    } catch {
      release();
      if (!signal.aborted) { setCapture('idle'); setError('녹음 실패 · 마이크 권한과 장치를 확인하세요.'); }
    }
  }
  async function upload() {
    if (!clip || !name.trim() || uploading || capture !== 'idle') return;
    const signal = life.current!.signal;
    setUploading(true); setError('');
    try {
      await request('voices?name=' + encodeURIComponent(name.trim()), { method: 'POST', body: clip, signal });
      if (!signal.aborted) uploaded();
    } catch (e) { if (!signal.aborted) setError(message(e)); }
    finally { if (!signal.aborted) setUploading(false); }
  }
  return <Modal title="목소리 등록" close={close} busy={uploading}>
    <label>목소리 이름<input maxLength={80} value={name} disabled={uploading} onChange={e => setName(e.target.value)}/></label>
    <p className="small muted">3~30초 · 10MiB 이하 · WAV, WebM, MP3, M4A</p>
    <MediaFileButton kind="audio" file={file} disabled={uploading || capture !== 'idle'} onSelect={chooseFile}/>
    {capture === 'recording'
      ? <button onClick={() => {
          if (window.mindMateRecorder) { setCapture('stopping'); window.mindMateRecorder.stop(); }
          else if (recorder.current?.state === 'recording') recorder.current.stop();
        }}>녹음 종료 · {seconds}초</button>
      : <button onClick={beginRecording} disabled={uploading || capture !== 'idle'}>{capture === 'asking' ? '마이크 권한 확인 중' : capture === 'stopping' ? '녹음 처리 중' : '녹음 시작'}</button>}
    {preview && <audio aria-label="등록할 음성 미리 듣기" controls src={preview} style={{ display:'block', width:'100%' }}/>}
    {error && <p role="alert" className="error">{error}</p>}
    <div className="row end"><button onClick={close} disabled={uploading}>취소</button><button className="primary" onClick={upload} disabled={!name.trim() || !clip || capture !== 'idle' || uploading}>{uploading ? '등록 중…' : '등록'}</button></div>
  </Modal>;
}
