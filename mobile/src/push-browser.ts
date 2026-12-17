// Browser-only operations. Permission is requested only by the enable button.
export function pushAvailability(): string | null {
  if (!window.isSecureContext) return 'HTTPS 연결 필요';
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    return ios ? '홈 화면에 앱을 추가한 뒤 실행 필요' : '이 브라우저는 푸시 알림을 지원하지 않음';
  }
  return null;
}

export function applicationKey(value: string): Uint8Array<ArrayBuffer> {
  if (!/^[A-Za-z0-9_-]{87}$/.test(value)) throw new Error('푸시 서버 키 확인 필요');
  const raw = atob(value.replace(/-/g, '+').replace(/_/g, '/') + '=');
  const bytes = Uint8Array.from(raw, char => char.charCodeAt(0));
  if (bytes.length !== 65 || bytes[0] !== 4) throw new Error('푸시 서버 키 확인 필요');
  return bytes;
}

export async function existingSubscription(): Promise<PushSubscription | null> {
  if (pushAvailability()) return null;
  const registration = await navigator.serviceWorker.getRegistration('/');
  if (!registration || !registration.active?.scriptURL.endsWith('/mindmate-push-sw.js')) return null;
  return registration.pushManager.getSubscription();
}

export async function registerPushWorker(): Promise<ServiceWorkerRegistration> {
  const registration = await navigator.serviceWorker.register('/mindmate-push-sw.js', { scope: '/', updateViaCache: 'none' });
  if (registration.active) return registration;
  // Bound startup without waiting forever for a blocked service-worker update.
  await new Promise<void>((resolve, reject) => {
    const worker = registration.installing ?? registration.waiting;
    if (!worker) { reject(new Error('알림 준비 실패')); return; }
    const timer = window.setTimeout(() => finish(new Error('알림 준비 시간 초과')), 10000);
    const finish = (error?: Error) => {
      clearTimeout(timer); worker.removeEventListener('statechange', changed);
      if (error) reject(error); else resolve();
    };
    const changed = () => {
      if (worker.state === 'activated') finish();
      else if (worker.state === 'redundant') finish(new Error('알림 준비 실패'));
    };
    worker.addEventListener('statechange', changed); changed();
  });
  return registration;
}

// Unsubscribing locally invalidates the old endpoint even when server cleanup fails.
// It does not request permission, register a worker, or create a new subscription.
export async function detachBrowserPush(): Promise<string | null> {
  const subscription = await existingSubscription();
  if (!subscription) return null;
  if (!(await subscription.unsubscribe())) throw new Error('알림 연결 해제 실패 · 다시 시도 필요');
  window.dispatchEvent(new Event('mindmate:push-changed'));
  return subscription.endpoint;
}
