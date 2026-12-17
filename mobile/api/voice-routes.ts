import express, { type Express, type RequestHandler, type Request, type Response } from 'express';

const root = '/api/v1/voices';
const voiceId = /^[0-9a-f]{32}$/;
const previewHandle = /^[0-9a-f]{48}$/;
const maxBytes = 10 * 1024 * 1024;
const maxPreviewBytes = 2 * 1024 * 1024;
type Session = { userId: string; apiKey: string; expires: number; previewBinding?: string };
type Dependencies = {
  remote: (session: Session, path: string, method?: string, body?: unknown, timeout?: number) => Promise<unknown>;
  userPath: (session: Session) => string;
  requireVoice: () => Promise<void>;
  requireVoiceSettings: () => Promise<void>;
  preparePreview: (session: Session, voiceId: string, revision: number, signal: AbortSignal) => Promise<globalThis.Response>;
  fetchPreview: (session: Session, handle: string, signal: AbortSignal) => Promise<globalThis.Response>;
  invalid: () => Error;
};

async function readPreview(response: globalThis.Response) {
  if (!response.body || response.headers.get('content-type')?.split(';')[0] !== 'audio/wav' ||
      !voiceId.test(response.headers.get('x-voice-id') ?? '') || !/^[1-9]\d*$/.test(response.headers.get('x-voice-revision') ?? '') ||
      response.headers.get('x-tts-model') !== 'qwen-1.7b' || Number(response.headers.get('content-length')) > maxPreviewBytes) {
    await response.body?.cancel();
    return null;
  }
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let length = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      length += value.length;
      if (length > maxPreviewBytes) { await reader.cancel(); return null; }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  const audio = Buffer.concat(chunks, length);
  if (length <= 44 || audio.toString('ascii', 0, 4) !== 'RIFF' || audio.toString('ascii', 8, 12) !== 'WAVE' ||
      audio.readUInt32LE(4) !== length - 8) return null;
  return audio;
}

/** Mounted after the mobile session and same-origin write checks. */
export function mountVoiceRoutes(app: Express, { remote, userPath, requireVoice, requireVoiceSettings, preparePreview, fetchPreview, invalid }: Dependencies) {
  type Call = (suffix?: string, method?: string, body?: unknown) => Promise<unknown>;
  function action(handler: (req: Request, call: Call) => Promise<unknown>, status = 200): RequestHandler {
    return (req, res, next) => {
      const run = async () => {
        await requireVoice();
        const session: Session = res.locals.session;
        const prefix = userPath(session) + '/voices';
        const data = await handler(req, (suffix = '', method = 'GET', body) => remote(session, prefix + suffix, method, body, 45000));
        res.status(status).json({ success: true, data });
      };
      void run().catch(next);
    };
  }
  function checkedId(id: unknown): string {
    if (typeof id !== 'string' || !voiceId.test(id)) throw invalid();
    return id;
  }
  function field(value: unknown, limit: number) {
    if (typeof value !== 'string' || !value.trim() || value.length > limit) throw invalid();
    return value.trim();
  }
  const binary = express.raw({ type: 'application/octet-stream', limit: maxBytes, inflate: false });
  const readAudio: RequestHandler = (req, res: Response, next) => binary(req, res, (err?: { status?: number }) => {
    if (!err) return next();
    const large = err.status === 413;
    res.status(large ? 413 : 400).json({ success: false, message: large ? '파일 크기는 10MiB 이하로 선택하세요.' : '음성 파일을 읽을 수 없습니다.' });
  });
  app.get(root, action((_req, call) => call()));
  app.post(root + '/:id/preview', async (req, res, next) => {
    const controller = new AbortController();
    const abort = () => controller.abort();
    res.once('close', abort);
    try {
      const id = checkedId(req.params.id);
      const version = req.query.revision;
      if (typeof version !== 'string' || !/^[1-9]\d*$/.test(version) || !Number.isSafeInteger(Number(version)) ||
          Object.keys(req.query).length !== 1 || Object.keys(req.body ?? {}).length) throw invalid();
      const revision = Number(version);
      const response = await preparePreview(res.locals.session, id, revision, controller.signal);
      const clip = await response.json().catch(() => null);
      if (controller.signal.aborted) return;
      if (typeof clip?.handle !== 'string' || !previewHandle.test(clip.handle) || !Number.isSafeInteger(clip.expires_at)) {
        res.status(502).json({ success: false, message: '미리 듣기 음성을 받지 못했습니다. 다시 시도해 주세요.' });
        return;
      }
      res.set('Cache-Control', 'private, no-store').json({ success: true,
        data: { url: root + '/previews/' + clip.handle, expires_at: clip.expires_at } });
    } catch (error) { if (!controller.signal.aborted) next(error); }
    finally { res.off('close', abort); }
  });
  // Serve a same-origin media URL for WebKit. All ranges share the same synthesized clip.
  app.get(root + '/previews/:handle', async (req, res, next) => {
    const controller = new AbortController();
    const abort = () => controller.abort();
    res.once('close', abort);
    try {
      const handle = req.params.handle;
      if (typeof handle !== 'string' || !previewHandle.test(handle)) throw invalid();
      const response = await fetchPreview(res.locals.session, handle, controller.signal);
      const audio = await readPreview(response).catch(() => null);
      if (controller.signal.aborted) return;
      if (!audio) {
        res.status(502).json({ success: false, message: '미리 듣기 음성을 읽을 수 없습니다.' });
        return;
      }
      res.set({ 'Cache-Control': 'private, no-store', 'Content-Type': 'audio/wav', 'Accept-Ranges': 'bytes' });
      res.vary('Cookie');
      let body = audio;
      if (req.headers.range) {
        const ranges = req.range(audio.length);
        if (!Array.isArray(ranges) || ranges.type !== 'bytes' || ranges.length !== 1) {
          res.status(416).set('Content-Range', 'bytes */' + audio.length).end();
          return;
        }
        const { start, end } = ranges[0];
        body = audio.subarray(start, end + 1);
        res.status(206).set('Content-Range', 'bytes ' + start + '-' + end + '/' + audio.length);
      }
      res.set('Content-Length', String(body.length)).end(req.method === 'HEAD' ? undefined : body);
    } catch (error) { if (!controller.signal.aborted) next(error); }
    finally { res.off('close', abort); }
  });
  app.post(root, readAudio, action((req, call) => {
    const name = field(req.query.name, 80);
    if (!Buffer.isBuffer(req.body) || !req.body.length || req.body.length > maxBytes) throw invalid();
    return call('?name=' + encodeURIComponent(name), 'POST', req.body);
  }, 202));
  app.get(root + '/preferences', action(async (_req, call) => {
    await requireVoiceSettings();
    return call('/preferences');
  }));
  app.put(root + '/preferences', action(async (req, call) => {
    await requireVoiceSettings();
    const { expected_version, preference } = req.body ?? {};
    if (!Number.isSafeInteger(expected_version) || expected_version < 0 || preference === undefined) throw invalid();
    if (preference === null) return call('/preferences', 'PUT', { expected_version, preference: null });
    if (preference.mode === 'realtime') {
      const { voice } = preference;
      if (typeof voice !== 'string' || !/^[a-z]{1,32}$/.test(voice)) throw invalid();
      return call('/preferences', 'PUT', { expected_version, preference: { mode: 'realtime', voice } });
    }
    const { mode, voice_id, revision, tts_model } = preference;
    if (mode !== 'custom' || !Number.isSafeInteger(revision) || revision < 1 ||
        !['qwen-1.7b', 'qwen-0.6b'].includes(tts_model)) throw invalid();
    checkedId(voice_id);
    return call('/preferences', 'PUT', { expected_version, preference: { mode, voice_id, revision, tts_model } });
  }));
  // A previously opened mobile page must reload before it can change the robot's voice.
  app.put(root + '/selection', (_req, res) => {
    res.status(410).json({ success: false, message: '앱을 새로고침한 뒤 목소리 설정을 저장하세요.' });
  });
  app.patch(root + '/:id', action(async (req, call) => {
    await requireVoiceSettings();
    return call('/' + checkedId(req.params.id) + '?require_unselected=true', 'PATCH', { transcript: field(req.body?.transcript, 2000) });
  }));
  app.delete(root + '/:id', action(async (req, call) => {
    await requireVoiceSettings();
    if (req.body?.confirm !== true) throw invalid();
    return call('/' + checkedId(req.params.id) + '?require_unselected=true', 'DELETE');
  }));
}
