import express, { type Request, type Response, type NextFunction } from 'express';
import { createCipheriv, createDecipheriv, createHash, randomBytes } from 'node:crypto';
import { mountVoiceRoutes } from './voice-routes';
import { mountAvatarRoutes } from './avatar-routes';
import { registerExhibitionRoutes } from './exhibition';
import { taskProcessingStatus } from './task-processing';
import { instructionRoute, maxInstructionJson } from './instructions';
import { registerPushRoutes } from './push';
import { registerTaskNoticeRoutes } from './task-notices';
import { isLanguage, isVersion, readLanguage } from '../src/response-language';

type Session = { userId: string; apiKey: string; expires: number; previewBinding?: string };
type Options = { baseUrl?: string; secret?: string; fetch?: typeof fetch; secureCookie?: boolean; companionContract?: boolean; prototypeAccount?: { userId: string; apiKey: string } | null };
class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}
const COOKIE = 'mindmate_session';
const TTL = 8 * 60 * 60 * 1000;
const unsupported = () => new ApiError(501, 'NOT_SUPPORTED', '이 기능은 서버 연결을 준비 중입니다. 변경 사항은 저장되지 않았습니다.');
const invalid = () => new ApiError(400, 'INVALID_INPUT', '입력한 내용을 확인해 주세요.');
const id = (value: unknown) => {
  if (typeof value !== 'string' || !/^[a-zA-Z0-9_-]{1,128}$/.test(value)) throw invalid();
  return encodeURIComponent(value);
};
const text = (value: unknown, max: number) => {
  if (typeof value !== 'string' || !value.trim() || value.length > max) throw invalid();
  return value.trim();
};
const validDate = (value: unknown) => {
  if (value === null) return null;
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value) ||
      Number.isNaN(Date.parse(value)) || new Date(value).toISOString().slice(0, 10) !== value) throw invalid();
  return value;
};

export function createApi(options: Options = {}) {
  const app = express();
  app.disable('x-powered-by');
  // Preserve the repository's Vercel rewrite without trusting arbitrary URLs.
  app.use((req, res, next) => {
    const rewrite = req.query.__path;
    if (rewrite !== undefined) {
      if (typeof rewrite !== 'string' || !/^\/(v1\/[a-zA-Z0-9_\/-]+|v1\/avatars\/[0-9a-f]{32}\/assets\/(idle|talk_1|talk_2)\.png|health)$/.test(rewrite)) {
        return res.status(400).json({ success: false, code: 'INVALID_PATH', message: '요청 경로를 확인해 주세요.' });
      }
      const parsed = new URL(req.url, 'http://localhost');
      parsed.searchParams.delete('__path');
      req.url = '/api' + rewrite + parsed.search;
    }
    next();
  });
  const baseUrl = (options.baseUrl ?? process.env.MINDMATE_API_URL ?? 'http://127.0.0.1:8000').replace(/\/$/, '');
  const url = new URL(baseUrl);
  if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error('Invalid MINDMATE_API_URL');
  const secret = options.secret ?? process.env.SESSION_SECRET;
  if (!secret && process.env.NODE_ENV === 'production') throw new Error('SESSION_SECRET is required in production');
  if (secret !== undefined && secret.length < 32) throw new Error('SESSION_SECRET must contain at least 32 characters');
  const key = createHash('sha256').update(secret ?? randomBytes(32)).digest();
  const transport = options.fetch ?? fetch;
  const secure = options.secureCookie ?? (process.env.COOKIE_SECURE ? process.env.COOKIE_SECURE === 'true' : process.env.NODE_ENV === 'production');
  const companion = options.companionContract ?? process.env.MINDMATE_COMPANION_CONTRACT === 'v1';
  const prototypeAccount = options.prototypeAccount !== undefined ? options.prototypeAccount :
    process.env.MINDMATE_PROTOTYPE_AUTOLOGIN === 'true' && process.env.MOBILE_TEST_USER_ID && process.env.MOBILE_TEST_API_KEY
      ? { userId: process.env.MOBILE_TEST_USER_ID, apiKey: process.env.MOBILE_TEST_API_KEY } : null;
  const cookieOptions = { httpOnly: true, secure, sameSite: 'strict' as const, path: '/api', maxAge: TTL };
  const seal = (s: Session) => {
    const iv = randomBytes(12);
    const cipher = createCipheriv('aes-256-gcm', key, iv);
    const encrypted = Buffer.concat([cipher.update(JSON.stringify(s)), cipher.final()]);
    return Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString('base64url');
  };
  const readSession = (req: Request): Session | null => {
    try {
      const cookie = req.headers.cookie?.split(';').map(s => s.trim()).find(s => s.startsWith(COOKIE + '='));
      if (!cookie || cookie.length > 4096) return null;
      const packed = Buffer.from(cookie.slice(COOKIE.length + 1), 'base64url');
      const decipher = createDecipheriv('aes-256-gcm', key, packed.subarray(0, 12));
      decipher.setAuthTag(packed.subarray(12, 28));
      const s = JSON.parse(Buffer.concat([decipher.update(packed.subarray(28)), decipher.final()]).toString());
      if (typeof s.userId !== 'string' || typeof s.apiKey !== 'string' || !Number.isFinite(s.expires) || s.expires <= Date.now()) return null;
      return { ...s, previewBinding: createHash('sha256').update(packed).digest('hex') };
    } catch { return null; }
  };
  // Upstream host is server configuration only. No client-selected URLs/redirects.
  const upstream = async (s: Session | null, path: string, method: string, body: unknown, timeout: number,
    accept = 'application/json', signal?: AbortSignal, previewBinding?: string,
    binaryHeaders?: { contentType: string; idempotencyKey: string }): Promise<globalThis.Response> => {
    let response: globalThis.Response;
    try {
      response = await transport(baseUrl + path, {
        method, redirect: 'error', signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeout)]) : AbortSignal.timeout(timeout),
        headers: { Accept: accept, 'User-Agent': 'MindMateMobile/1.0',
          ...(previewBinding ? { 'X-Mindmate-Preview-Session': previewBinding } : {}),
          ...(s ? { 'X-API-Key': s.apiKey } : {}), ...(body === undefined ? {} : { 'Content-Type': Buffer.isBuffer(body) ? (binaryHeaders?.contentType ?? 'application/octet-stream') : 'application/json' }),
          ...(binaryHeaders ? { 'Idempotency-Key': binaryHeaders.idempotencyKey } : {}) },
        ...(body === undefined ? {} : { body: Buffer.isBuffer(body) ? new Uint8Array(body) : JSON.stringify(body) }),
      });
    } catch (error) {
      const timeout = error instanceof Error && ['TimeoutError', 'AbortError'].includes(error.name);
      throw new ApiError(timeout ? 504 : 502, timeout ? 'UPSTREAM_TIMEOUT' : 'UPSTREAM_UNAVAILABLE',
        method === 'GET' || previewBinding ? '서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.' : '서버 응답을 확인하지 못했습니다. 반영 여부를 새로 조회한 뒤 다시 시도해 주세요.');
    }
    if (!response.ok) {
      await response.body?.cancel().catch(() => {});
      // Only propagate known document failures, never the upstream body or arbitrary headers.
      if (method === 'POST' && /^\/users\/[^/]+\/instructions(?:\/(?:generate|edit))?$/.test(path)) {
        const code = response.headers.get('X-MindMate-PDF-Error') ?? '';
        if ((response.status === 413 && ['PDF_PAGE_LIMIT', 'PDF_TEXT_LIMIT'].includes(code)) ||
            (response.status === 422 && ['PDF_PASSWORD', 'PDF_NO_TEXT', 'PDF_UNREADABLE'].includes(code))) {
          throw new ApiError(response.status, code, '첨부한 PDF를 확인해 주세요.');
        }
      }
      const messages: Record<number, string> = {
        401: '사용자 ID 또는 API 키를 확인해 주세요.', 403: '이 작업에 접근 권한이 없습니다.',
        404: '요청한 항목을 찾을 수 없습니다.', 405: '서버에서 아직 지원하지 않는 작업입니다.',
        409: '다른 곳에서 내용이 변경되었습니다. 새로고침 후 다시 시도해 주세요.',
        422: '서버가 입력 내용을 처리하지 못했습니다. 내용을 확인해 주세요.', 429: '요청이 많습니다. 잠시 후 다시 시도해 주세요.',
      };
      throw new ApiError(response.status >= 500 ? 502 : response.status, 'UPSTREAM_ERROR', messages[response.status] ?? '서버가 요청을 처리하지 못했습니다.');
    }
    return response;
  };
  const remote = async (s: Session | null, path: string, method = 'GET', body?: unknown, timeout = 15000): Promise<any> => {
    const response = await upstream(s, path, method, body, timeout);
    if (response.status === 204) return null;
    try { return await response.json(); } catch { throw new ApiError(502, 'INVALID_RESPONSE', '서버 응답을 읽을 수 없습니다.'); }
  };
  const userPath = (s: Session) => '/users/' + id(s.userId);
  let schemaCache: { value: any; expires: number } | undefined;
  const capabilities = async () => {
    let schema: any;
    try {
      if (!schemaCache || schemaCache.expires < Date.now()) schemaCache = { value: await remote(null, '/openapi.json'), expires: Date.now() + 60000 };
      schema = schemaCache.value;
    } catch { schema = null; }
    const has = (p: string, m: string) => !!schema?.paths?.[p]?.[m];
    const taskParameters = schema?.paths?.['/users/{user_id}/future-tasks']?.get?.parameters;
    const taskPages = Array.isArray(taskParameters) && taskParameters.some((p: any) => p.in === 'query' && p.name === 'offset') &&
      taskParameters.some((p: any) => p.in === 'query' && p.name === 'bucket' && Array.isArray(p.schema?.enum) && ['pending_upcoming', 'pending_overdue'].every(v => p.schema.enum.includes(v)));
    return {
      schemaAvailable: !!schema?.paths,
      profileEdit: has('/users/{user_id}/profile', 'get') && has('/users/{user_id}/profile', 'patch'),
      instructions: has('/users/{user_id}/instructions', 'get') && has('/users/{user_id}/instructions', 'post') &&
        has('/users/{user_id}/instructions/generate', 'post') && has('/users/{user_id}/instructions/{preset_id}/apply', 'post') &&
        has('/users/{user_id}/instructions/{preset_id}', 'delete'),
      instructionEdit: has('/users/{user_id}/instructions/edit', 'post'),
      responseLanguage: has('/users/{user_id}/response-language', 'get') && has('/users/{user_id}/response-language', 'put'),
      memoryPending: has('/users/{user_id}/memory-pending/status', 'get'),
      taskProcessing: has('/users/{user_id}/task-processing/status', 'get'),
      taskNotices: has('/users/{user_id}/task-notices', 'get') && has('/users/{user_id}/task-notices/{notice_id}/seen', 'post') && has('/users/{user_id}/task-notices/{notice_id}/dismiss', 'post'),
      webPush: has('/users/{user_id}/push-config', 'get') && has('/users/{user_id}/push-subscriptions', 'post') && has('/users/{user_id}/push-subscriptions', 'delete') && has('/users/{user_id}/push-subscription-status', 'post'),
      exhibitionReminders: has('/users/{user_id}/exhibition/reminders', 'get') && has('/users/{user_id}/exhibition/reminders', 'post'),
      avatars: has('/users/{user_id}/avatars', 'get') && has('/users/{user_id}/avatars', 'post') &&
        has('/users/{user_id}/avatars/{avatar_id}', 'get') && has('/users/{user_id}/avatars/{avatar_id}', 'delete') &&
        has('/users/{user_id}/avatars/current', 'get') && has('/users/{user_id}/avatars/selection', 'put'),
      voices: has('/users/{user_id}/voices', 'get') && has('/users/{user_id}/voices', 'post') &&
        has('/users/{user_id}/voices/{voice_id}', 'patch') && has('/users/{user_id}/voices/{voice_id}', 'delete') &&
        has('/users/{user_id}/voices/selection', 'put'),
      voiceSettings: has('/users/{user_id}/voices/preferences', 'get') && has('/users/{user_id}/voices/preferences', 'put'),
      personalVoicePreview: has('/users/{user_id}/inference/tts/voices/{voice_id}/preview', 'post') &&
        has('/users/{user_id}/inference/tts/voices/previews/{handle}', 'get'),
      facts: has('/users/{user_id}/facts', 'get'), sessions: has('/users/{user_id}/sessions', 'get'),
      factEdit: has('/users/{user_id}/facts/{memory_id}', 'patch'), factDelete: has('/users/{user_id}/facts/{memory_id}', 'delete'),
      tasks: has('/users/{user_id}/future-tasks', 'get'),
      taskPages,
      usage: has('/users/{user_id}/usage-sessions', 'get'),
      taskEdit: companion && has('/users/{user_id}/future-tasks/{task_id}', 'patch'),
      taskDelete: companion && has('/users/{user_id}/future-tasks/{task_id}', 'delete'),
      device: companion && has('/users/{user_id}/device', 'get'),
      pair: companion && has('/users/{user_id}/device/pair', 'post') && has('/users/{user_id}/device', 'delete'),
      settings: companion && has('/users/{user_id}/proactive-settings', 'get') && has('/users/{user_id}/proactive-settings', 'put'),
      deliveries: companion && has('/users/{user_id}/reminder-deliveries', 'get'),
      extract: has('/users/{user_id}/sessions/{session_id}/extract', 'post'),
    };
  };
  const requireCapability = async (name: keyof Awaited<ReturnType<typeof capabilities>>) => {
    if (!(await capabilities())[name]) throw unsupported();
  };
  const route = (fn: (req: Request, res: Response) => Promise<unknown>) => (req: Request, res: Response, next: NextFunction) => { Promise.resolve(fn(req, res)).catch(next); };
  const ok = (res: Response, data: unknown) => res.json({ success: true, data });
  app.use('/api', (req, res, next) => {
    res.set({ 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer' });
    if (!['GET', 'HEAD', 'OPTIONS'].includes(req.method)) {
      const origin = req.get('origin');
      let sameOrigin = true;
      try { if (origin) sameOrigin = new URL(origin).host === req.get('host'); } catch { sameOrigin = false; }
      if (!sameOrigin || req.get('sec-fetch-site') === 'cross-site' || req.get('x-mindmate-request') !== '1') {
        return res.status(403).json({ success: false, code: 'ORIGIN_REJECTED', message: '앱에서 다시 요청해 주세요.' });
      }
    }
    next();
  });
  const ordinaryJson = express.json({ limit: '64kb' });
  const instructionJson = express.json({ limit: maxInstructionJson });
  app.use((req, res, next) => {
    if (req.method !== 'POST' || !['/api/v1/instructions', '/api/v1/instructions/generate', '/api/v1/instructions/edit'].includes(req.url)) {
      return ordinaryJson(req, res, next);
    }
    // Authenticate before accepting a multi-megabyte document.
    const session = readSession(req);
    if (!session) return next(new ApiError(401, 'LOGIN_REQUIRED', '계정을 연결해 주세요.'));
    if (req.get('X-Mindmate-Account') !== session.userId) {
      return next(new ApiError(409, 'ACCOUNT_CHANGED', '연결 계정이 변경되었습니다. 앱을 새로고침하세요.'));
    }
    instructionJson(req, res, err => {
      if (err?.type === 'entity.too.large') return next(new ApiError(413, 'DOCUMENT_SIZE', 'PDF는 합계 6MiB까지 첨부할 수 있습니다.'));
      next(err);
    });
  });
  app.get('/api/health', (_req, res) => ok(res, { status: 'ok' }));
  app.get('/api/v1/auth', (req, res) => ok(res, { authenticated: !!readSession(req), defaultAvailable: !!prototypeAccount }));
  const attempts = new Map<string, { count: number; until: number }>();
  const authenticate = async (req: Request, res: Response, credentials: { userId?: unknown; apiKey?: unknown }) => {
    const address = req.ip ?? 'unknown';
    for (const [k, v] of attempts) if (v.until < Date.now()) attempts.delete(k);
    const attempt = attempts.get(address) ?? { count: 0, until: Date.now() + 60000 };
    if (++attempt.count > 10 || attempts.size > 10000) throw new ApiError(429, 'RATE_LIMIT', '잠시 후 다시 연결해 주세요.');
    attempts.set(address, attempt);
    const userId = text(credentials.userId, 128); id(userId);
    const apiKey = text(credentials.apiKey, 512);
    if (!/^[\x21-\x7e]+$/.test(apiKey)) throw invalid();
    const s = { userId, apiKey, expires: Date.now() + TTL };
    const p = await remote(s, userPath(s));
    if (p?.user_id !== userId || typeof p?.user_name !== 'string') throw new ApiError(502, 'INVALID_RESPONSE', '사용자 정보를 확인하지 못했습니다.');
    res.cookie(COOKIE, seal(s), cookieOptions);
    return ok(res, { userId, userName: p.user_name });
  };
  app.post('/api/v1/auth/login', route(async (req, res) => authenticate(req, res, req.body ?? {})));
  app.post('/api/v1/auth/default', route(async (req, res) => {
    if (!prototypeAccount) throw new ApiError(404, 'DEFAULT_UNAVAILABLE', '기본 테스트 계정이 설정되지 않았습니다.');
    return authenticate(req, res, prototypeAccount);
  }));
  app.post('/api/v1/auth/logout', (_req, res) => {
    res.clearCookie(COOKIE, { ...cookieOptions, maxAge: undefined });
    ok(res, null);
  });
  app.use('/api/v1', (req, res, next) => {
    const s = readSession(req);
    if (!s) return res.status(401).json({ success: false, code: 'LOGIN_REQUIRED', message: '계정을 연결해 주세요.' });
    res.locals.session = s; next();
  });
  app.get('/api/v1/profile', route(async (_req, res) => {
    const s = res.locals.session as Session;
    const p = await remote(s, userPath(s));
    if (p?.user_id !== s.userId) throw new ApiError(502, 'INVALID_RESPONSE', '사용자 정보를 확인하지 못했습니다.');
    return ok(res, { userId: s.userId, userName: p.user_name, robotName: p.robot_name ?? null });
  }));
  mountAvatarRoutes(app, { remote, userPath, invalid, requireAvatars: () => requireCapability('avatars'),
    upload: (s, name, body, contentType, idempotencyKey, signal) => upstream(s,
      userPath(s) + '/avatars?name=' + encodeURIComponent(name), 'POST', body, 45000,
      'application/json', signal, undefined, { contentType, idempotencyKey }),
    fetchAsset: (s, avatarId, frame, signal) => upstream(s,
      userPath(s) + '/avatars/' + avatarId + '/assets/' + frame + '.png', 'GET', undefined, 15000, 'image/png', signal) });
  mountVoiceRoutes(app, { remote, userPath, invalid, requireVoice: () => requireCapability('voices'),
    requireVoiceSettings: () => requireCapability('voiceSettings'),
    preparePreview: async (s, voiceId, revision, signal) => {
      await requireCapability('personalVoicePreview');
      return upstream(s, userPath(s) + '/inference/tts/voices/' + voiceId + '/preview?revision=' + revision,
        'POST', undefined, 95000, 'application/json', signal, s.previewBinding);
    },
    fetchPreview: (s, handle, signal) => upstream(s, userPath(s) + '/inference/tts/voices/previews/' + handle,
      'GET', undefined, 15000, 'audio/wav', signal, s.previewBinding) });
  registerExhibitionRoutes(app, { route, remote, userPath, requireCapability, invalid, ok });
  registerTaskNoticeRoutes(app, { route, remote, userPath, requireCapability, invalid, ok });
  registerPushRoutes(app, { route, remote, userPath, requireCapability, invalid, ok,
    invalidResponse: () => new ApiError(502, 'INVALID_RESPONSE', '알림 서버 응답 확인 실패') });
  app.get('/api/v1/capabilities', route(async (_req, res) => ok(res, await capabilities())));
  // Only the authenticated cookie selects the upstream account. Another tab may have replaced it.
  const responseLanguage = route(async (req, res) => {
    const s = res.locals.session as Session;
    const writing = req.method === 'PUT';
    const account = req.get('X-Mindmate-Account');
    if ((writing || account !== undefined) && account !== s.userId) {
      throw new ApiError(409, 'ACCOUNT_CHANGED', '연결 계정이 변경되었습니다. 앱을 새로고침하세요.');
    }
    const body = req.body;
    if (writing && (!isLanguage(body?.response_language) || !isVersion(body?.expected_version) ||
        Object.keys(body).length !== 2)) throw invalid();
    await requireCapability('responseLanguage');
    const value = readLanguage(await remote(s, userPath(s) + '/response-language', writing ? 'PUT' : 'GET',
      writing ? { response_language: body.response_language, expected_version: body.expected_version } : undefined));
    if (!value || (writing && (value.response_language !== body.response_language || value.version !== body.expected_version + 1))) {
      throw new ApiError(502, 'INVALID_RESPONSE', '답변 언어를 확인하지 못했습니다.');
    }
    return ok(res, value);
  });
  app.get('/api/v1/response-language', responseLanguage);
  app.put('/api/v1/response-language', responseLanguage);
  const editableProfile = (s: Session, data: any) => {
    const fields = ['user_name', 'robot_name', 'persona'] as const;
    if (data?.user_id !== s.userId || typeof data.version !== 'string' || !/^[a-f0-9]{64}$/.test(data.version) ||
        fields.some(k => data[k] !== null && typeof data[k] !== 'string')) {
      throw new ApiError(502, 'INVALID_RESPONSE', '프로필을 확인하지 못했습니다.');
    }
    return { user_name: data.user_name, robot_name: data.robot_name, persona: data.persona, version: data.version };
  };
  function checkProfileAccount(req: {get(name: string): string | undefined}, session: Session) {
    const expected = req.get('X-Mindmate-Account');
    if (expected !== undefined && expected !== session.userId) {
      throw new ApiError(409, 'ACCOUNT_CHANGED', '연결 계정이 변경되었습니다. 앱을 새로고침하세요.');
    }
  }
  app.all(['/api/v1/instructions', '/api/v1/instructions/:part', '/api/v1/instructions/:part/apply'], route(async (req, res) => {
    const s = res.locals.session as Session;
    if (req.get('X-Mindmate-Account') !== s.userId) {
      throw new ApiError(409, 'ACCOUNT_CHANGED', '연결 계정이 변경되었습니다. 앱을 새로고침하세요.');
    }
    if (req.url.includes('?')) throw invalid();
    await requireCapability('instructions');
    if (req.method === 'POST' && req.path === '/api/v1/instructions/edit') await requireCapability('instructionEdit');
    return ok(res, await instructionRoute(req.path.slice('/api/v1/'.length), req.method, req.body, {
      userId: s.userId, invalid,
      profile: value => editableProfile(s, value),
      call: (suffix, method, body, timeout) => remote(s, userPath(s) + suffix, method, body, timeout),
      invalidResponse: () => new ApiError(502, 'INVALID_RESPONSE', '지시사항을 확인하지 못했습니다.'),
    }));
  }));
  app.get('/api/v1/profile/preferences', route(async (req, res) => {
    await requireCapability('profileEdit');
    const s = res.locals.session as Session;
    checkProfileAccount(req, s);
    return ok(res, editableProfile(s, await remote(s, userPath(s) + '/profile')));
  }));
  app.patch('/api/v1/profile/preferences', route(async (req, res) => {
    await requireCapability('profileEdit');
    const s = res.locals.session as Session;
    checkProfileAccount(req, s);
    const b = req.body;
    if (typeof b?.expected_version !== 'string' || !/^[a-f0-9]{64}$/.test(b.expected_version)) throw invalid();
    const patch = { user_name: text(b.user_name, 80), robot_name: text(b.robot_name, 80),
      persona: text(b.persona, 2000), expected_version: b.expected_version };
    return ok(res, editableProfile(s, await remote(s, userPath(s) + '/profile', 'PATCH', patch)));
  }));
  app.get('/api/v1/memory-pending', route(async (_req, res) => {
    await requireCapability('memoryPending');
    const s = res.locals.session as Session;
    const data = await remote(s, userPath(s) + '/memory-pending/status');
    if (!Number.isSafeInteger(data?.pending_count) || data.pending_count < 0 ||
        !Number.isSafeInteger(data.batch_size) || data.batch_size <= 0) {
      throw new ApiError(502, 'INVALID_RESPONSE', '정리 대기 수를 확인하지 못했습니다.');
    }
    return ok(res, { pending_count: data.pending_count, batch_size: data.batch_size });
  }));
  app.get('/api/v1/task-processing', route(async (_req, res) => {
    await requireCapability('taskProcessing');
    const s = res.locals.session as Session;
    const data = taskProcessingStatus(await remote(s, userPath(s) + '/task-processing/status'));
    if (!data) throw new ApiError(502, 'INVALID_RESPONSE', '일정 처리 상태를 확인하지 못했습니다.');
    return ok(res, data);
  }));
  app.get('/api/v1/usage', route(async (req, res) => {
    await requireCapability('usage');
    const s = res.locals.session as Session;
    const before = req.query.before;
    if (before !== undefined && (typeof before !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(before))) throw invalid();
    const data = await remote(s, userPath(s) + '/usage-sessions?limit=20' + (before ? '&before=' + encodeURIComponent(before as string) : ''));
    if (!Array.isArray(data?.items) || data.items.some((r: any) => !r || r.user_id !== s.userId ||
      typeof r.usage_id !== 'string' || typeof r.started_at !== 'string' || !Number.isFinite(r.duration_seconds) || r.duration_seconds < 0 ||
      !['active', 'completed', 'interrupted'].includes(r.status)) ||
      !(data.next_cursor === null || typeof data.next_cursor === 'string')) {
      throw new ApiError(502, 'INVALID_RESPONSE', '사용시간 응답을 확인하지 못했습니다.');
    }
    return ok(res, data);
  }));
  for (const [local, upstream] of [['facts', 'facts?include_expired=true'], ['sessions', 'sessions'], ['tasks', 'future-tasks?limit=500']] as const) {
    app.get('/api/v1/' + local, route(async (req, res) => {
      const s = res.locals.session as Session;
      let path: string = upstream;
      if (local === 'tasks' && (req.query.bucket !== undefined || req.query.offset !== undefined || req.query.limit !== undefined)) {
        const { bucket, offset = '0', limit = '100' } = req.query;
        if ((bucket !== 'pending_upcoming' && bucket !== 'pending_overdue') || typeof offset !== 'string' || !/^(0|[1-9]\d{0,8})$/.test(offset) ||
            typeof limit !== 'string' || !/^\d{1,3}$/.test(limit) || Number(limit) < 1 || Number(limit) > 500) throw invalid();
        await requireCapability('taskPages');
        path = 'future-tasks?bucket=' + bucket + '&limit=' + Number(limit) + '&offset=' + Number(offset);
      }
      const data = await remote(s, userPath(s) + '/' + path);
      if (!Array.isArray(data) || data.some(row => !row || typeof row !== 'object' || (row.user_id !== undefined && row.user_id !== s.userId))) {
        throw new ApiError(502, 'INVALID_RESPONSE', '목록 응답을 확인하지 못했습니다.');
      }
      return ok(res, data);
    }));
  }
  app.patch('/api/v1/facts/:id', route(async (req, res) => {
    await requireCapability('factEdit');
    const s = res.locals.session as Session;
    if (typeof req.body?.expected_content !== 'string' || req.body.expected_content.length > 10000) throw invalid();
    const body = { content: text(req.body?.content, 10000), expected_content: req.body.expected_content };
    return ok(res, await remote(s, userPath(s) + '/facts/' + id(req.params.id), 'PATCH', body, 30000));
  }));
  app.delete('/api/v1/facts/:id', route(async (req, res) => {
    await requireCapability('factDelete');
    if (req.body?.confirm !== true) throw invalid();
    const s = res.locals.session as Session;
    return ok(res, await remote(s, userPath(s) + '/facts/' + id(req.params.id), 'DELETE'));
  }));
  app.post('/api/v1/sessions/:id/extract', route(async (req, res) => {
    await requireCapability('extract');
    if (req.body?.confirm !== true) throw invalid();
    const s = res.locals.session as Session;
    return ok(res, await remote(s, userPath(s) + '/sessions/' + id(req.params.id) + '/extract', 'POST', undefined, 900000));
  }));
  // Draft companion v1 is explicitly gated until the integration session implements it.
  for (const [local, upstream, cap] of [['device', 'device', 'device'], ['settings', 'proactive-settings', 'settings'], ['deliveries', 'reminder-deliveries', 'deliveries']] as const) {
    app.get('/api/v1/' + local, route(async (_req, res) => {
      await requireCapability(cap);
      const s = res.locals.session as Session;
      return ok(res, await remote(s, userPath(s) + '/' + upstream));
    }));
  }
  app.post('/api/v1/deliveries/:id/received', route(async (req, res) => {
    await requireCapability('deliveries');
    const s = res.locals.session as Session;
    return ok(res, await remote(s, userPath(s) + '/reminder-deliveries/' + id(req.params.id) + '/received', 'POST'));
  }));
  app.post('/api/v1/device/pair', route(async (req, res) => {
    await requireCapability('pair'); const s = res.locals.session as Session;
    return ok(res, await remote(s, userPath(s) + '/device/pair', 'POST', { code: text(req.body?.code, 128) }));
  }));
  app.delete('/api/v1/device', route(async (req, res) => {
    await requireCapability('pair');
    if (req.body?.confirm !== true || !Number.isInteger(req.body.revision) || req.body.revision < 0) throw invalid();
    const s = res.locals.session as Session;
    return ok(res, await remote(s, userPath(s) + '/device', 'DELETE', { revision: req.body.revision }));
  }));
  app.put('/api/v1/settings', route(async (req, res) => {
    await requireCapability('settings'); const s = res.locals.session as Session; const b = req.body;
    if (typeof b?.enabled !== 'boolean' || typeof b.timezone !== 'string' || !Number.isInteger(b.settings_version) || b.settings_version < 0 || !Array.isArray(b.windows) || b.windows.length > 168) throw invalid();
    try { new Intl.DateTimeFormat('en', { timeZone: b.timezone }).format(); } catch { throw invalid(); }
    const time = (t: unknown) => typeof t === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(t);
    const windows = b.windows.map((w: any) => {
      if (!w || !Number.isInteger(w.day) || w.day < 0 || w.day > 6 || !time(w.start) || (!time(w.end) && w.end !== '24:00') || w.start === w.end) throw invalid();
      return { day: w.day, start: w.start, end: w.end };
    });
    if (b.pause_until !== null && (typeof b.pause_until !== 'string' || !/([zZ]|[+-]\d\d:\d\d)$/.test(b.pause_until) || !Number.isFinite(Date.parse(b.pause_until)))) throw invalid();
    let weekly_schedule;
    if (b.weekly_schedule !== undefined && b.weekly_schedule !== null) {
      if (!Array.isArray(b.weekly_schedule) || b.weekly_schedule.length !== 7) throw invalid();
      const days = new Set<number>();
      weekly_schedule = b.weekly_schedule.map((d: any) => {
        if (!d || !Number.isInteger(d.day) || d.day < 0 || d.day > 6 || days.has(d.day) || typeof d.enabled !== 'boolean' || !Array.isArray(d.hours) || d.hours.length > 24 || new Set(d.hours).size !== d.hours.length || d.hours.some((h: unknown) => !Number.isInteger(h) || Number(h) < 0 || Number(h) > 23)) throw invalid();
        days.add(d.day);
        return { day: d.day, enabled: d.enabled, hours: [...d.hours].sort((a: number, b: number) => a - b) };
      });
    }
    if (b.proactive_frequency !== undefined && !['high','medium','low'].includes(b.proactive_frequency)) throw invalid();
    return ok(res, await remote(s, userPath(s) + '/proactive-settings', 'PUT', { enabled: b.enabled, timezone: b.timezone, windows, pause_until: b.pause_until, settings_version: b.settings_version, ...(weekly_schedule === undefined ? {} : { weekly_schedule }),
      ...(b.proactive_frequency === undefined ? {} : { proactive_frequency: b.proactive_frequency }) }));
  }));
  app.patch('/api/v1/tasks/:id', route(async (req, res) => {
    await requireCapability('taskEdit'); const s = res.locals.session as Session; const b = req.body;
    if (!Number.isInteger(b?.revision) || b.revision < 0 || !['pending', 'completed', 'cancelled'].includes(b.status)) throw invalid();
    const due_date = validDate(b.due_date);
    if (!due_date) throw new ApiError(400, 'DATE_REQUIRED', '할 일의 날짜를 선택해 주세요.');
    if (b.due_time !== null && (typeof b.due_time !== 'string' || !/^([01]\d|2[0-3]):[0-5]\d$/.test(b.due_time) || !due_date)) throw invalid();
    const precision = b.due_time === null ? (due_date === null ? 'unspecified' : 'date') : b.time_precision === 'hour' && b.due_time.endsWith(':00') ? 'hour' : 'minute';
    return ok(res, await remote(s, userPath(s) + '/future-tasks/' + id(req.params.id), 'PATCH', { title: text(b.title, 500), due_date, due_time: b.due_time, time_precision: precision, status: b.status, revision: b.revision }));
  }));
  app.delete('/api/v1/tasks/:id', route(async (req, res) => {
    await requireCapability('taskDelete');
    if (req.body?.confirm !== true || !Number.isInteger(req.body?.revision) || req.body.revision < 0) throw invalid();
    const s = res.locals.session as Session;
    return ok(res, await remote(s, userPath(s) + '/future-tasks/' + id(req.params.id), 'DELETE', { revision: req.body.revision }));
  }));
  app.use('/api', (_req, res) => res.status(404).json({ success: false, code: 'NOT_FOUND', message: '지원하지 않는 요청입니다.' }));
  app.use((err: any, _req: Request, res: Response, _next: NextFunction) => {
    if (err instanceof ApiError) return res.status(err.status).json({ success: false, code: err.code, message: err.message });
    if (err.type === 'entity.parse.failed' || err.type === 'entity.too.large') return res.status(400).json({ success: false, code: 'INVALID_INPUT', message: '요청 내용을 확인해 주세요.' });
    return res.status(500).json({ success: false, code: 'INTERNAL_ERROR', message: '요청 처리 중 오류가 발생했습니다.' });
  });
  return app;
}
export const app = createApi();
export default app;
