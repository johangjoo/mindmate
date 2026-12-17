import express, { type Express, type Request, type Response, type RequestHandler } from 'express';

const root = '/api/v1/avatars';
const avatarId = /^[0-9a-f]{32}$/;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const maxBytes = 10 * 1024 * 1024;
const imageTypes = ['image/png', 'image/jpeg', 'image/webp'];
type Session = { userId: string; apiKey: string; expires: number };
type Dependencies = {
  remote: (session: Session, path: string, method?: string, body?: unknown, timeout?: number) => Promise<unknown>;
  userPath: (session: Session) => string;
  requireAvatars: () => Promise<void>;
  upload: (session: Session, name: string, body: Buffer, contentType: string, idempotencyKey: string, signal: AbortSignal) => Promise<globalThis.Response>;
  fetchAsset: (session: Session, id: string, frame: string, signal: AbortSignal) => Promise<globalThis.Response>;
  invalid: () => Error;
};

/** Session-scoped routes; client URLs and filenames are never upstream paths. */
export function mountAvatarRoutes(app: Express, deps: Dependencies) {
  const { remote, userPath, requireAvatars, invalid } = deps;
  const checkedId = (value: unknown) => {
    if (typeof value !== 'string' || !avatarId.test(value)) throw invalid();
    return value;
  };
  const action = (handler: (req: Request, session: Session) => Promise<unknown>): RequestHandler => (req, res, next) => {
    void (async () => {
      await requireAvatars();
      const data = await handler(req, res.locals.session);
      res.json({ success: true, data });
    })().catch(next);
  };
  const prefix = (session: Session) => userPath(session) + '/avatars';
  app.get(root, action((_req, s) => remote(s, prefix(s))));
  app.get(root + '/current', action((_req, s) => remote(s, prefix(s) + '/current')));
  app.get(root + '/:id', action((req, s) => remote(s, prefix(s) + '/' + checkedId(req.params.id))));
  app.put(root + '/selection', action((req, s) => {
    const { avatar_id, selection_version } = req.body ?? {};
    if (!Number.isSafeInteger(selection_version) || selection_version < 0) throw invalid();
    if (avatar_id !== null) checkedId(avatar_id);
    return remote(s, prefix(s) + '/selection', 'PUT', { avatar_id, selection_version });
  }));
  app.delete(root + '/:id', action((req, s) => remote(s, prefix(s) + '/' + checkedId(req.params.id), 'DELETE')));
  const raw = express.raw({ type: imageTypes, limit: maxBytes, inflate: false });
  const readImage: RequestHandler = (req, res, next) => raw(req, res, (error?: { status?: number }) => {
    if (!error) return next();
    res.status(error.status === 413 ? 413 : 400).json({ success: false,
      message: error.status === 413 ? '사진은 10MB 이하로 선택하세요.' : '사진을 읽을 수 없습니다.' });
  });
  app.post(root, readImage, (req, res, next) => {
    const controller = new AbortController();
    const abort = () => controller.abort();
    res.once('close', abort);
    void (async () => {
      await requireAvatars();
      const contentType = req.get('content-type')?.split(';')[0] ?? '';
      const name = req.query.name, key = req.get('idempotency-key') ?? '';
      if (typeof name !== 'string' || !name.trim() || name.length > 80 || !uuid.test(key) ||
          !imageTypes.includes(contentType) || !Buffer.isBuffer(req.body) || !req.body.length || req.body.length > maxBytes) throw invalid();
      const response = await deps.upload(res.locals.session, name.trim(), req.body, contentType, key, controller.signal);
      const data = await response.json();
      if (!controller.signal.aborted) res.status(202).json({ success: true, data });
    })().catch(error => { if (!controller.signal.aborted) next(error); }).finally(() => res.off('close', abort));
  });
  app.get(root + '/:id/assets/:frame.png', (req, res, next) => {
    const controller = new AbortController();
    const abort = () => controller.abort();
    res.once('close', abort);
    void (async () => {
      await requireAvatars();
      const id = checkedId(req.params.id), frame = req.params.frame;
      if (typeof frame !== 'string' || !['idle', 'talk_1', 'talk_2'].includes(frame)) throw invalid();
      const response = await deps.fetchAsset(res.locals.session, id, frame, controller.signal);
      if (!response.body || response.headers.get('content-type')?.split(';')[0] !== 'image/png' ||
          Number(response.headers.get('content-length')) > maxBytes) {
        await response.body?.cancel(); throw new Error('Invalid avatar asset');
      }
      const reader = response.body.getReader();
      const chunks: Uint8Array[] = []; let length = 0;
      try {
        while (true) {
          const { done, value } = await reader.read(); if (done) break;
          length += value.length;
          if (length > maxBytes) { await reader.cancel(); throw new Error('Avatar asset too large'); }
          chunks.push(value);
        }
      } finally { reader.releaseLock(); }
      const image = Buffer.concat(chunks, length);
      if (image.length < 24 || !image.subarray(0, 8).equals(Buffer.from([137,80,78,71,13,10,26,10])) ||
          image.toString('ascii', 12, 16) !== 'IHDR' || image.readUInt32BE(16) !== 768 || image.readUInt32BE(20) !== 768) throw new Error('Invalid avatar PNG');
      if (!controller.signal.aborted) {
        res.set({ 'Content-Type': 'image/png', 'Cache-Control': 'private, no-store', 'Content-Length': String(image.length) });
        res.vary('Cookie'); res.end(image);
      }
    })().catch(error => { if (!controller.signal.aborted) next(error); }).finally(() => res.off('close', abort));
  });
}
