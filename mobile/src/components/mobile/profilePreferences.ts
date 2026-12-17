import { useEffect, useRef, useState } from 'react';
import { message, request, RequestError } from '../../api';

type ProfileFields = { user_name: string | null; robot_name: string | null; persona: string | null };
type Preferences = ProfileFields & { version: string };
type Changes = {user_name:string} | {robot_name:string; persona:string};

// The server compares the revision of the entire profile, even for a one-field edit.
// Never use a newly fetched revision to write values from an older form.
export function useProfileEdit(userId: string, enabled: boolean, onSaved: () => void) {
  const [snapshot, setSnapshot] = useState<Preferences|null>(null);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(enabled);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const active = useRef<AbortController|null>(null);
  useEffect(() => {
    setError(''); setSaved(false); setSnapshot(null); setLoading(enabled); setBusy(false);
    if (!enabled) return;
    const read = new AbortController();
    request<Preferences>('profile/preferences', { signal: read.signal, expectedAccount: userId })
      .then(value => { if (!read.signal.aborted) setSnapshot(value); })
      .catch(e => { if (!read.signal.aborted) setError(message(e)); })
      .finally(() => { if (!read.signal.aborted) setLoading(false); });
    return () => { read.abort(); active.current?.abort(); active.current = null; };
  }, [enabled, userId, revision]);

  async function save(changes: Changes) {
    if (!snapshot || loading || active.current) return;
    const { version, ...fields } = snapshot;
    const body = { ...fields, ...changes, expected_version: version };
    // A legacy profile may have no user name. This default is shown before saving.
    if ('robot_name' in changes && !body.user_name?.trim()) body.user_name = '사용자';
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setError(''); setSaved(false);
    try {
      const next = await request<Preferences>('profile/preferences', {
        method: 'PATCH', body, signal: controller.signal, expectedAccount: userId,
      });
      if (controller.signal.aborted) return;
      setSnapshot(next); setSaved(true); onSaved();
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof RequestError && e.status === 409
        ? '다른 기기에서 프로필이나 연결 계정이 변경됐습니다. 최신 내용을 확인하세요.' : message(e));
    } finally {
      if (active.current === controller) active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return {snapshot, loading, busy, error, saved, save, reload: () => setRevision(v => v+1)};
}
