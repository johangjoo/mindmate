/* Push only. No fetch handler, offline cache, API key, account or task content. */
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('push', event => {
  let payload = {};
  try { payload = event.data?.json() ?? {}; } catch { /* A generic notice needs no private payload. */ }
  const id = typeof payload.notice_id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(payload.notice_id)
    ? payload.notice_id : 'pending';
  event.waitUntil(self.registration.showNotification('MindMate 알림', {
    body: '확인할 일정이 있습니다.',
    icon: '/icon-192.png', badge: '/icon-192.png',
    tag: 'mindmate-' + id, renotify: false,
    data: { view: 'tasks' },
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const target = clients.find(client => {
      try { return new URL(client.url).origin === self.location.origin; } catch { return false; }
    });
    if (target) {
      target.postMessage({ type: 'mindmate:open-tasks' });
      await target.focus();
    } else await self.clients.openWindow('/#tasks');
  })());
});
