import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { message, request, RequestError } from '../../api';
import { isLanguage, languageLabels, readLanguage, type LanguageSetting } from '../../response-language';

const path = 'response-language';
const invalidResponse = () => new RequestError('답변 언어를 확인하지 못했습니다.', 502);

export function ResponseLanguage({ userId }: { userId: string }) {
  const [saved, setSaved] = useState<LanguageSetting | null>(null);
  // Retain the version the user edited, even as the displayed server value changes.
  const [draft, setDraft] = useState<LanguageSetting | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const read = useRef<AbortController | null>(null);
  const write = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    if (document.hidden || read.current || write.current) return;
    const op = new AbortController();
    read.current = op;
    try {
      const value = readLanguage(await request(path, { expectedAccount: userId, signal: op.signal }));
      if (op.signal.aborted) return;
      if (!value) throw invalidResponse();
      setSaved(value);
      setDraft(d => d?.response_language === value.response_language ? null : d);
      setError('');
    } catch (e) {
      if (!op.signal.aborted) setError(message(e));
    } finally {
      if (read.current === op) read.current = null;
    }
  }, [userId]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(refresh, 10000);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
      read.current?.abort(); read.current = null;
      write.current?.abort(); write.current = null;
    };
  }, [refresh]);

  async function save() {
    if (!draft || !saved || write.current || error) return;
    read.current?.abort(); read.current = null;
    const op = new AbortController();
    write.current = op;
    setSaving(true);
    try {
      const value = readLanguage(await request(path, {
        method: 'PUT', expectedAccount: userId, signal: op.signal,
        body: { response_language: draft.response_language, expected_version: saved.version },
      }));
      if (op.signal.aborted) return;
      if (!value || value.response_language !== draft.response_language || value.version !== saved.version + 1) {
        throw invalidResponse();
      }
      setSaved(value); setDraft(null);
    } catch (e) {
      if (op.signal.aborted) return;
      setError(message(e));
      if (e instanceof RequestError && e.status === 409 && e.code !== 'ACCOUNT_CHANGED') {
        write.current = null;
        void refresh();
      }
    } finally {
      if (!op.signal.aborted) { write.current = null; setSaving(false); }
    }
  }

  const conflict = saved && draft && saved.version !== draft.version;
  return <article className="card language-settings" aria-labelledby="language-heading">
    <div className="row between">
      <h2 id="language-heading">답변 언어</h2>
      <button type="button" className="icon-button" aria-label="답변 언어 새로고침" disabled={saving}
        onClick={refresh}><RefreshCw size={17}/></button>
    </div>
    {saved ? <>
      <div className="language-options">
        <select aria-labelledby="language-heading" disabled={saving} value={(draft ?? saved).response_language}
          onChange={e => {
            const value = e.currentTarget.value;
            if (isLanguage(value)) setDraft(value === saved.response_language ? null : { response_language: value, version: saved.version });
          }}>
          {Object.entries(languageLabels).map(([code, label]) =>
            <option key={code} value={code}>{code === 'auto' ? '자동 (사용자 언어)' : label}</option>)}
        </select>
        <button className="primary" type="button" aria-label="답변 언어 저장" onClick={save}
          disabled={saving || !draft || !!error}>{saving ? '저장 중…' : '저장'}</button>
      </div>
      <p role="status" className="small muted">저장된 언어 · {languageLabels[saved.response_language]}</p>
      {conflict && <div className="language-conflict">
        <p role="status" className="small">다른 기기에서 변경됨 · 저장하면 내 선택으로 변경</p>
        <button disabled={saving} type="button" onClick={() => setDraft(null)}>저장된 언어 사용</button>
      </div>}
    </> : !error && <p role="status" className="muted">불러오는 중…</p>}
    {error && <p role="alert" className="error">{error}</p>}
  </article>;
}
