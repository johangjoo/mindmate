import { normalizeTaskNotices, normalizeTaskNoticeReceipt } from '../../api/task-notices';
import { taskProcessingStatus } from '../../api/task-processing';
import { instructionRoute } from '../../api/instructions';
import { isLanguage, isVersion, readLanguage } from '../../src/response-language';
import type { Capabilities } from '../../src/mobile-types';

// The native bridge binds the request to the signed-in account. No route accepts
// a user ID, API key or arbitrary upstream path from the page.
export type Call = ((suffix: string, method?: string, body?: unknown) => Promise<any>) & { userId?: string };

const capabilities: Required<Capabilities> & { taskPages: boolean } = {
  schemaAvailable: true, profileEdit: true, instructions: true, instructionEdit: true, responseLanguage: true, memoryPending: true,
  taskProcessing: true, taskNotices: true, webPush: false, exhibitionReminders: true,
  avatars: true, voices: true, voiceSettings: true, personalVoicePreview: true,
  facts: true, sessions: true, factEdit: true, factDelete: true, tasks: true,
  taskPages: true, usage: true, taskEdit: true, taskDelete: true, device: true,
  pair: false, settings: true, deliveries: true, extract: true,
};

const invalid = () => new Error('입력한 내용을 확인해 주세요.');
const clock = (s: unknown) => typeof s === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(s);
const digest = (s: unknown) => typeof s === 'string' && /^[a-f0-9]{64}$/.test(s);
const weekday = (n: unknown) => isVersion(n) && n <= 6;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function text(value: unknown, max: number) {
  if (typeof value !== 'string' || !value.trim() || value.length > max) throw invalid();
  return value.trim();
}

function accountMatches(id: unknown, call: Call) {
  return typeof id === 'string' && !!id && (call.userId === undefined || id === call.userId);
}

function preferences(value: any, call: Call) {
  if (!accountMatches(value?.user_id, call) || !digest(value.version) ||
      ['user_name', 'robot_name', 'persona'].some(k => value[k] !== null && typeof value[k] !== 'string')) {
    throw new Error('프로필을 확인하지 못했습니다.');
  }
  const { user_name, robot_name, persona, version } = value;
  return { user_name, robot_name, persona, version };
}

function taskList(query: URLSearchParams) {
  if (!query.toString()) return '/future-tasks?limit=500';
  const bucket = query.get('bucket');
  const limit = query.get('limit') ?? '100';
  const offset = query.get('offset') ?? '0';
  if ((bucket !== 'pending_upcoming' && bucket !== 'pending_overdue') ||
      !/^(0|[1-9]\d{0,8})$/.test(offset) || !/^\d{1,3}$/.test(limit) ||
      Number(limit) < 1 || Number(limit) > 500) throw invalid();
  return '/future-tasks?bucket=' + bucket + '&limit=' + Number(limit) + '&offset=' + Number(offset);
}

function taskPatch(b: any) {
  if (!isVersion(b?.revision) || !['pending', 'completed', 'cancelled'].includes(b.status)) throw invalid();
  const { due_date, due_time, status, revision } = b;
  if (typeof due_date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(due_date) ||
      !Number.isFinite(Date.parse(due_date)) || new Date(due_date).toISOString().slice(0, 10) !== due_date) {
    throw new Error('할 일의 날짜를 확인해 주세요.');
  }
  if (due_time !== null && !clock(due_time)) throw invalid();
  const time_precision = due_time === null ? 'date' :
    b.time_precision === 'hour' && due_time.endsWith(':00') ? 'hour' : 'minute';
  return { title: text(b.title, 500), due_date, due_time, time_precision, status, revision };
}

function proactiveSettings(b: any) {
  if (typeof b?.enabled !== 'boolean' || typeof b.timezone !== 'string' || !isVersion(b.settings_version) ||
      !Array.isArray(b.windows) || b.windows.length > 168) throw invalid();
  const { enabled, timezone, pause_until, settings_version, proactive_frequency } = b;
  try { new Intl.DateTimeFormat('en', { timeZone: timezone }); } catch { throw invalid(); }
  const windows = b.windows.map((w: any) => {
    if (!weekday(w?.day) || !clock(w.start) || (!clock(w.end) && w.end !== '24:00') || w.start === w.end) throw invalid();
    return { day: w.day, start: w.start, end: w.end };
  });
  if (pause_until !== null && (typeof pause_until !== 'string' || !/([zZ]|[+-]\d\d:\d\d)$/.test(pause_until) ||
      !Number.isFinite(Date.parse(pause_until)))) throw invalid();
  let weekly_schedule;
  if (b.weekly_schedule != null) {
    if (!Array.isArray(b.weekly_schedule) || b.weekly_schedule.length !== 7) throw invalid();
    const days = new Set<number>();
    weekly_schedule = b.weekly_schedule.map((d: any) => {
      if (!weekday(d?.day) || days.has(d.day) || typeof d.enabled !== 'boolean' || !Array.isArray(d.hours) ||
          d.hours.length > 24 || new Set(d.hours).size !== d.hours.length ||
          d.hours.some((h: unknown) => !isVersion(h) || h > 23)) throw invalid();
      days.add(d.day);
      return { day: d.day, enabled: d.enabled, hours: [...d.hours].sort((a, b) => a - b) };
    });
  }
  if (proactive_frequency !== undefined && !['high', 'medium', 'low'].includes(proactive_frequency)) throw invalid();
  return { enabled, timezone, windows, pause_until, settings_version,
    ...(weekly_schedule === undefined ? {} : { weekly_schedule }),
    ...(proactive_frequency === undefined ? {} : { proactive_frequency }) };
}

export async function route(path: string, method: string, body: any, call: Call): Promise<any> {
  const [name, search, extra] = path.split('?');
  if (extra !== undefined || path.includes('#')) throw invalid();
  const query = new URLSearchParams(search);
  const keys = method !== 'GET' ? [] : name === 'tasks' ? ['bucket', 'limit', 'offset'] : name === 'usage' ? ['before'] : [];
  for (const key of query.keys()) {
    if (!keys.includes(key) || query.getAll(key).length !== 1) throw invalid();
  }

  if (name === 'instructions' || name.startsWith('instructions/')) {
    if (!call.userId) throw invalid();
    return instructionRoute(name, method, body, {
      userId: call.userId, invalid, profile: value => preferences(value, call),
      call: (path, verb, payload) => call(path, verb, payload),
      invalidResponse: () => new Error('지시사항을 확인하지 못했습니다.'),
    });
  }

  switch (method + ' ' + name) {
    case 'GET capabilities': return { ...capabilities };
    case 'GET profile/preferences': return preferences(await call('/profile'), call);
    case 'PATCH profile/preferences': {
      if (!digest(body?.expected_version)) throw invalid();
      const patch = { user_name: text(body.user_name, 80), robot_name: text(body.robot_name, 80),
        persona: text(body.persona, 2000), expected_version: body.expected_version };
      return preferences(await call('/profile', 'PATCH', patch), call);
    }
    case 'GET response-language':
    case 'PUT response-language': {
      const writing = method === 'PUT';
      if (writing && (!isLanguage(body?.response_language) || !isVersion(body?.expected_version) ||
          Object.keys(body).length !== 2)) throw invalid();
      const result = readLanguage(await call('/response-language', method, writing ? body : undefined));
      if (!result || (writing && (result.response_language !== body.response_language ||
          result.version !== body.expected_version + 1))) throw new Error('답변 언어를 확인하지 못했습니다.');
      return result;
    }
    case 'GET memory-pending': {
      const value = await call('/memory-pending/status');
      if (!isVersion(value?.pending_count) || !isVersion(value.batch_size) || value.batch_size < 1) {
        throw new Error('정리 대기 수를 확인하지 못했습니다.');
      }
      return { pending_count: value.pending_count, batch_size: value.batch_size };
    }
    case 'GET task-processing': {
      const value = taskProcessingStatus(await call('/task-processing/status'));
      if (!value) throw new Error('일정 처리 상태를 확인하지 못했습니다.');
      return value;
    }
    case 'GET usage': {
      const before = query.get('before');
      if (before !== null && !uuid.test(before)) throw invalid();
      const data = await call('/usage-sessions?limit=20' + (before ? '&before=' + before : ''));
      if (!Array.isArray(data?.items) || data.items.some((row: any) => !accountMatches(row?.user_id, call) ||
          typeof row.usage_id !== 'string' || typeof row.started_at !== 'string' ||
          !Number.isFinite(row.duration_seconds) || row.duration_seconds < 0 ||
          !['active', 'completed', 'interrupted'].includes(row.status)) ||
          !(data.next_cursor === null || typeof data.next_cursor === 'string')) {
        throw new Error('사용시간을 확인하지 못했습니다.');
      }
      return data;
    }
    case 'GET tasks':
    case 'GET sessions':
    case 'GET facts': {
      const suffix = name === 'tasks' ? taskList(query) : name === 'facts' ? '/facts?include_expired=true' : '/sessions';
      const rows = await call(suffix);
      if (!Array.isArray(rows) || rows.some(row => !row || typeof row !== 'object' || Array.isArray(row) ||
          (row.user_id !== undefined && !accountMatches(row.user_id, call)))) {
        throw new Error('목록을 확인하지 못했습니다.');
      }
      return rows;
    }
    case 'GET device': return call('/device');
    case 'GET settings': return call('/proactive-settings');
    case 'PUT settings': return call('/proactive-settings', 'PUT', proactiveSettings(body));
    case 'GET deliveries': return call('/reminder-deliveries');
    case 'GET exhibition/reminders': return call('/exhibition/reminders');
    case 'POST exhibition/reminders': {
      if (body?.confirm !== true || !['prepare', 'reset'].includes(body.action) || !digest(body.version)) throw invalid();
      const title = body.action === 'prepare' ? text(body.title, 150) : undefined;
      return call('/exhibition/reminders', 'POST', { action: body.action, confirm: true, version: body.version,
        ...(title ? { title } : {}) });
    }
    case 'GET task-notices': {
      const data = normalizeTaskNotices(await call('/task-notices'));
      if (!data) throw new Error('일정 알림을 확인하지 못했습니다.');
      return data;
    }
  }

  const item = /^(facts|tasks)\/([a-zA-Z0-9_-]{1,128})$/.exec(name);
  if (item && (method === 'PATCH' || method === 'DELETE')) {
    const fact = item[1] === 'facts';
    const suffix = (fact ? '/facts/' : '/future-tasks/') + item[2];
    if (method === 'DELETE') {
      if (body?.confirm !== true || (!fact && !isVersion(body.revision))) throw invalid();
      return call(suffix, 'DELETE', fact ? undefined : { revision: body.revision });
    }
    if (!fact) return call(suffix, 'PATCH', taskPatch(body));
    if (typeof body?.expected_content !== 'string' || body.expected_content.length > 10000) throw invalid();
    return call(suffix, 'PATCH', { content: text(body.content, 10000), expected_content: body.expected_content });
  }
  if (method === 'POST') {
    const extract = /^sessions\/([a-zA-Z0-9_-]{1,128})\/extract$/.exec(name);
    if (extract) {
      if (body?.confirm !== true) throw invalid();
      return call('/sessions/' + extract[1] + '/extract', 'POST');
    }
    const delivery = /^deliveries\/([a-zA-Z0-9_-]{1,128})\/received$/.exec(name);
    if (delivery) return call('/reminder-deliveries/' + delivery[1] + '/received', 'POST');
    const notice = /^task-notices\/([0-9a-f]{32})\/(seen|dismiss)$/.exec(name);
    if (notice) {
      if (body !== undefined && (!body || typeof body !== 'object' || Array.isArray(body) || Object.keys(body).length)) throw invalid();
      const receipt = normalizeTaskNoticeReceipt(await call('/task-notices/' + notice[1] + '/' + notice[2], 'POST'));
      if (!receipt || receipt.notice_id !== notice[1] || receipt[notice[2] === 'seen' ? 'seen_at' : 'dismissed_at'] === null) {
        throw new Error('일정 알림 상태를 확인하지 못했습니다.');
      }
      return receipt;
    }
  }
  throw new Error('지원하지 않는 요청입니다.');
}
