import { useEffect, useRef, useState } from 'react';
import { message, request, useResource } from '../../api';
import { applicationKey, detachBrowserPush, existingSubscription, pushAvailability, registerPushWorker } from '../../push-browser';

type Config = { enabled: boolean; public_key: string | null };
export function PushSettings({ enabled }: { enabled: boolean }) {
  const config = useResource<Config>(enabled ? 'push/config' : null);
  const [subscribed, setSubscribed] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [permission, setPermission] = useState('Notification' in window ? Notification.permission : 'default');
  const [revision, setRevision] = useState(0);
  const mounted = useRef(true);
  const unavailable = pushAvailability();
  useEffect(() => {
    mounted.current = true;
    const changed = () => setRevision(v => v + 1);
    window.addEventListener('mindmate:push-changed', changed);
    return () => { mounted.current = false; window.removeEventListener('mindmate:push-changed', changed); };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setSubscribed(null);
    if (enabled && !unavailable) void existingSubscription().then(async subscription => {
      const result = subscription ? await request<{ subscribed: boolean }>('push/status', { method: 'POST', body: { endpoint: subscription.endpoint }, signal: controller.signal }) : { subscribed: false };
      if (!controller.signal.aborted) { setSubscribed(result.subscribed); setPermission(Notification.permission); }
    }).catch(e => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [enabled, unavailable, revision]);
  const enable = async () => {
    if (busy || unavailable || !config.data?.enabled || !config.data.public_key) return;
    setBusy(true); setError('');
    let created: PushSubscription | null = null;
    try {
      // Must run before awaiting worker/network work to preserve the user gesture.
      const permission = await Notification.requestPermission();
      if (!mounted.current) return;
      setPermission(permission);
      if (permission !== 'granted') { setSubscribed(false); return; }
      const registration = await registerPushWorker();
      if (!mounted.current) return;
      let subscription = await registration.pushManager.getSubscription();
      if (!mounted.current) return;
      if (!subscription) created = subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: applicationKey(config.data.public_key) });
      if (!mounted.current) { if (created) await created.unsubscribe(); return; }
      const value = subscription.toJSON();
      await request('push/subscriptions', { method: 'POST', body: { endpoint: value.endpoint, keys: value.keys } });
      if (mounted.current) { setSubscribed(true); window.dispatchEvent(new Event('mindmate:push-changed')); }
      else if (created) await created.unsubscribe();
    } catch (e) {
      if (created) await created.unsubscribe().catch(() => false);
      if (mounted.current) { setSubscribed(null); setError(e instanceof Error && !(e as any).status ? '브라우저 알림 연결 실패 · 권한과 연결 확인 필요' : message(e)); }
    } finally { if (mounted.current) setBusy(false); }
  };
  const disable = async () => {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const endpoint = await detachBrowserPush();
      if (endpoint) await request('push/subscriptions', { method: 'DELETE', body: { endpoint } });
      if (mounted.current) setSubscribed(false);
    } catch (e) { if (mounted.current) { setSubscribed(null); setError(message(e)); } }
    finally { if (mounted.current) setBusy(false); }
  };
  const status = unavailable ?? (!enabled ? '서버 연결 준비 중' : config.loading ? '서버 확인 중' : config.error ? '서버 확인 실패' : !config.data?.enabled ? '서버 푸시 꺼짐' : permission === 'denied' ? '브라우저에서 알림 차단됨' : subscribed === true ? '이 기기 알림 연결됨' : subscribed === false ? '이 기기 알림 꺼짐' : '등록 상태 확인 중');
  return <article className="card" aria-label="휴대폰 푸시 알림">
    <h2>휴대폰 푸시 알림</h2><p role="status">{status}</p>
    <p className="small muted">잠금 화면에는 일정 내용 없이 알림만 표시</p>
    {permission === 'denied' && <p className="small">브라우저 설정에서 알림 허용 필요</p>}
    {(error || config.error) && <p className="error" role="alert">{error || config.error}</p>}
    <div className="row wrap">
      <button disabled={busy || !!unavailable || !config.data?.enabled || permission === 'denied' || subscribed === true} onClick={() => void enable()}>{busy ? '처리 중…' : '이 기기 알림 켜기'}</button>
      <button disabled={busy || !!unavailable || !enabled} onClick={() => void disable()}>이 기기 알림 끄기</button>
      <button disabled={busy} onClick={() => { setError(''); config.reload(); setRevision(v => v + 1); }}>상태 확인</button>
    </div>
  </article>;
}
