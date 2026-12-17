import type { Express, Request, RequestHandler, Response } from 'express';

type Session = { userId: string; apiKey: string; expires: number };
type Proxy = {
  route: (fn: (req: Request, res: Response) => Promise<unknown>) => RequestHandler;
  remote: (s: Session, path: string, method?: string, body?: unknown) => Promise<any>;
  userPath: (s: Session) => string;
  requireCapability: (key: 'webPush') => Promise<void>;
  invalid: () => Error;
  invalidResponse: () => Error;
  ok: (res: Response, data: unknown) => Response;
};
export function pushEndpoint(value: unknown): string {
  if (typeof value !== 'string' || value.length > 2048) throw new Error('endpoint');
  const url = new URL(value);
  if (url.protocol !== 'https:' || url.username || url.password || url.hash) throw new Error('endpoint');
  return value;
}
export function pushKeys(value: any) {
  if (!value || typeof value.p256dh !== 'string' || !/^[A-Za-z0-9_-]{87}$/.test(value.p256dh) ||
      typeof value.auth !== 'string' || !/^[A-Za-z0-9_-]{22}$/.test(value.auth)) throw new Error('keys');
  const pub = Buffer.from(value.p256dh, 'base64url');
  if (pub.length !== 65 || pub[0] !== 4 || Buffer.from(value.auth, 'base64url').length !== 16) throw new Error('keys');
  return { p256dh: value.p256dh, auth: value.auth };
}
export function registerPushRoutes(app: Express, p: Proxy) {
  app.get('/api/v1/push/config', p.route(async (_req, res) => {
    await p.requireCapability('webPush');
    const data = await p.remote(res.locals.session, p.userPath(res.locals.session) + '/push-config');
    if (!data || typeof data.enabled !== 'boolean' || (data.enabled && data.public_key === null) ||
        (data.public_key !== null && (typeof data.public_key !== 'string' || !/^[A-Za-z0-9_-]{87}$/.test(data.public_key) || Buffer.from(data.public_key, 'base64url')[0] !== 4))) throw p.invalidResponse();
    return p.ok(res, { enabled: data.enabled, public_key: data.public_key });
  }));
  for (const [local, upstream, method, expected] of [
    ['subscriptions', 'push-subscriptions', 'POST', true],
    ['subscriptions', 'push-subscriptions', 'DELETE', false],
    ['status', 'push-subscription-status', 'POST', null],
  ] as const) {
    app[method === 'DELETE' ? 'delete' : 'post']('/api/v1/push/' + local, p.route(async (req, res) => {
      await p.requireCapability('webPush');
      let body;
      try { body = { endpoint: pushEndpoint(req.body?.endpoint), ...(expected === true ? { keys: pushKeys(req.body?.keys) } : {}) }; }
      catch { throw p.invalid(); }
      const data = await p.remote(res.locals.session, p.userPath(res.locals.session) + '/' + upstream, method, body);
      if (!data || typeof data.subscribed !== 'boolean' || (expected !== null && data.subscribed !== expected)) throw p.invalidResponse();
      return p.ok(res, { subscribed: data.subscribed });
    }));
  }
}
