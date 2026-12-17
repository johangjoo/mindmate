import type { Express, Request, RequestHandler, Response } from 'express';

type Session = { userId: string; apiKey: string; expires: number };
type Dependencies = {
  route: (fn: (req: Request, res: Response) => Promise<unknown>) => RequestHandler;
  remote: (session: Session, path: string, method?: string, body?: unknown) => Promise<unknown>;
  userPath: (session: Session) => string;
  requireCapability: (key: 'taskNotices') => Promise<void>;
  invalid: () => Error;
  ok: (res: Response, data: unknown) => Response;
};

export type TaskNoticeReceipt = { notice_id: string; seen_at: string | null; dismissed_at: string | null };
export type TaskNotice = TaskNoticeReceipt & {
  task_id: number; task_version: string; title: string;
  due_date: string; due_time: string | null; timezone: string; kind: 'last_chance';
  created_at: string; send_before_at: string; expires_at: string;
};
export type TaskNoticeFeed = { items: TaskNotice[]; server_time: string; unseen_count: number };

const noticeId = /^[0-9a-f]{32}$/;
const version = /^[0-9a-f]{64}$/;
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const count = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) >= 0;
function date(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value) && !value.startsWith('0000-') &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
}
function instant(value: unknown): value is string {
  return typeof value === 'string' && value.length <= 40 &&
    /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,9})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(value) &&
    date(value.slice(0, 10)) && Number.isFinite(Date.parse(value));
}
const nullableInstant = (value: unknown): value is string | null => value === null || instant(value);
function timezone(value: unknown): value is string {
  if (typeof value !== 'string' || !/^[A-Za-z][A-Za-z0-9_+./-]{0,63}$/.test(value)) return false;
  try { new Intl.DateTimeFormat('en', { timeZone: value }); return true; } catch { return false; }
}
const clock = (value: unknown): value is string | null => value === null || typeof value === 'string' &&
  /^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,6})?)?$/.test(value);

/** Preserve only receipt fields. Receiving or dismissing a notice never completes its task. */
export function normalizeTaskNoticeReceipt(value: unknown): TaskNoticeReceipt | null {
  if (!record(value) || typeof value.notice_id !== 'string' || !noticeId.test(value.notice_id) ||
      !nullableInstant(value.seen_at) || !nullableInstant(value.dismissed_at)) return null;
  return { notice_id: value.notice_id, seen_at: value.seen_at, dismissed_at: value.dismissed_at };
}

function normalizeNotice(value: unknown): TaskNotice | null {
  const receipt = normalizeTaskNoticeReceipt(value);
  if (!record(value) || !receipt || !count(value.task_id) || value.task_id === 0 ||
      typeof value.task_version !== 'string' || !version.test(value.task_version) ||
      typeof value.title !== 'string' || !value.title.trim() || value.title.length > 2000 ||
      !date(value.due_date) || !clock(value.due_time) || !timezone(value.timezone) || value.kind !== 'last_chance' ||
      !instant(value.created_at) || !instant(value.send_before_at) || !instant(value.expires_at)) return null;
  return { ...receipt, task_id: value.task_id, task_version: value.task_version, title: value.title,
    due_date: value.due_date, due_time: value.due_time, timezone: value.timezone, kind: value.kind,
    created_at: value.created_at, send_before_at: value.send_before_at, expires_at: value.expires_at };
}

/** Reject a malformed page as a whole; do not silently turn missing notices into an empty list. */
export function normalizeTaskNotices(value: unknown): TaskNoticeFeed | null {
  if (!record(value) || !Array.isArray(value.items) || value.items.length > 100 || !instant(value.server_time)) return null;
  const items: TaskNotice[] = [];
  const ids = new Set<string>();
  for (const raw of value.items) {
    const item = normalizeNotice(raw);
    if (!item || ids.has(item.notice_id)) return null;
    ids.add(item.notice_id); items.push(item);
  }
  const unseen_count = items.filter(item => item.seen_at === null && item.dismissed_at === null).length;
  if (value.unseen_count !== undefined && (!count(value.unseen_count) || value.unseen_count !== unseen_count)) return null;
  return { items, server_time: value.server_time, unseen_count };
}

const invalidResponse = (res: Response) => res.status(502).json({ success: false, code: 'INVALID_RESPONSE',
  message: '일정 알림 상태를 확인하지 못했습니다. 다시 조회해 주세요.' });

/** Mounted after the BFF's cookie authentication and same-origin write guards. */
export function registerTaskNoticeRoutes(app: Express, proxy: Dependencies) {
  const root = '/api/v1/task-notices';
  const upstream = (res: Response) => proxy.userPath(res.locals.session) + '/task-notices';
  app.get(root, proxy.route(async (_req, res) => {
    await proxy.requireCapability('taskNotices');
    const data = normalizeTaskNotices(await proxy.remote(res.locals.session, upstream(res)));
    return data ? proxy.ok(res, data) : invalidResponse(res);
  }));
  for (const action of ['seen', 'dismiss'] as const) {
    app.post(root + '/:id/' + action, proxy.route(async (req, res) => {
      await proxy.requireCapability('taskNotices');
      const id = req.params.id;
      if (typeof id !== 'string' || !noticeId.test(id) ||
          req.body !== undefined && (!record(req.body) || Object.keys(req.body).length > 0)) throw proxy.invalid();
      const data = normalizeTaskNoticeReceipt(await proxy.remote(res.locals.session,
        upstream(res) + '/' + encodeURIComponent(id) + '/' + action, 'POST'));
      if (!data || data.notice_id !== id || data[action === 'seen' ? 'seen_at' : 'dismissed_at'] === null) return invalidResponse(res);
      return proxy.ok(res, data);
    }));
  }
}
