import type { Express, Request, RequestHandler, Response } from 'express';

type Session = { userId: string; apiKey: string; expires: number };
type Proxy = {
  route: (fn: (req: Request, res: Response) => Promise<unknown>) => RequestHandler;
  remote: (s: Session, path: string, method?: string, body?: unknown) => Promise<unknown>;
  userPath: (s: Session) => string;
  requireCapability: (key: 'exhibitionReminders') => Promise<void>;
  invalid: () => Error;
  ok: (res: Response, data: unknown) => Response;
};

export function registerExhibitionRoutes(app: Express, proxy: Proxy) {
  const url = '/api/v1/exhibition/reminders';
  const upstream = (res: Response) => proxy.userPath(res.locals.session) + '/exhibition/reminders';
  app.get(url, proxy.route(async (_req, res) => {
    await proxy.requireCapability('exhibitionReminders');
    return proxy.ok(res, await proxy.remote(res.locals.session, upstream(res)));
  }));
  app.post(url, proxy.route(async (req, res) => {
    await proxy.requireCapability('exhibitionReminders');
    const body = req.body;
    if (body?.confirm !== true || !['prepare','reset'].includes(body.action) ||
        typeof body.version !== 'string' || !/^[a-f0-9]{64}$/.test(body.version)) throw proxy.invalid();
    const title = body.action === 'prepare' && typeof body.title === 'string' ? body.title.trim() : '';
    if (body.action === 'prepare' && (!title || title.length > 150)) throw proxy.invalid();
    const data = { action: body.action, confirm: true, version: body.version, ...(title ? { title } : {}) };
    return proxy.ok(res, await proxy.remote(res.locals.session, upstream(res), 'POST', data));
  }));
}
