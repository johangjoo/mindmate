/** Android equivalents of the mobile voice/avatar routes. No credentials live here. */
export type MediaCall = (suffix: string, method?: string, body?: unknown,
  headers?: Record<string, string>, binary?: boolean) => Promise<any>;

const id = /^[0-9a-f]{32}$/;
const handle = /^[0-9a-f]{48}$/;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const imageTypes = new Set(['image/png', 'image/jpeg', 'image/webp']);
const maxUpload = 10 * 1024 * 1024;
const maxPreview = 2 * 1024 * 1024;
const json = { 'Content-Type': 'application/json' };

function invalid(): never { throw new Error('요청 내용을 확인해 주세요.'); }
function object(value: unknown): Record<string, any> {
  if (!value || typeof value !== 'object' || Array.isArray(value) || value instanceof ArrayBuffer) invalid();
  return value as Record<string, any>;
}
function field(value: unknown, limit: number): string {
  if (typeof value !== 'string' || !value.trim() || value.length > limit) invalid();
  return value.trim();
}
function integer(value: unknown, minimum: number): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < minimum) invalid();
  return value;
}
function checkedId(value: unknown): string {
  if (typeof value !== 'string' || !id.test(value)) invalid();
  return value;
}
function empty(value: unknown): void {
  if (value === undefined) return;
  if (Object.keys(object(value)).length) invalid();
}
function queryOnly(query: URLSearchParams, allowed: string[]): void {
  const seen = new Set<string>();
  for (const key of query.keys()) {
    if (!allowed.includes(key) || seen.has(key)) invalid();
    seen.add(key);
  }
}
function revision(value: string | null): number {
  if (value === null || !/^[1-9]\d*$/.test(value)) invalid();
  return integer(Number(value), 1);
}
function upload(body: unknown, headers: Headers, kind: 'voice' | 'avatar'): ArrayBuffer {
  if (!(body instanceof ArrayBuffer) || body.byteLength === 0) invalid();
  if (body.byteLength > maxUpload) {
    throw new Error(kind === 'voice' ? '파일 크기는 10MiB 이하로 선택하세요.' : '사진은 10MB 이하로 선택하세요.');
  }
  const encoding = headers.get('Content-Encoding');
  if (encoding && encoding !== 'identity') invalid();
  return body;
}

async function bytes(response: Response, contentType: string, maximum: number): Promise<Uint8Array<ArrayBuffer>> {
  const fail = () => new Error(contentType === 'audio/wav'
    ? '미리 듣기 음성을 읽을 수 없습니다.' : '캐릭터 이미지를 읽을 수 없습니다.');
  const length = response.headers.get('Content-Length');
  if (!response.ok || response.status !== 200 || !response.body ||
      response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() !== contentType ||
      (length !== null && (!/^\d+$/.test(length) || !Number.isSafeInteger(Number(length)) || Number(length) > maximum))) {
    await response.body?.cancel().catch(() => {});
    throw fail();
  }
  const chunks: Uint8Array[] = [];
  let total = 0;
  const reader = response.body.getReader();
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      total += next.value.byteLength;
      if (total > maximum) { await reader.cancel(); throw fail(); }
      chunks.push(next.value);
    }
  } catch {
    await reader.cancel().catch(() => {});
    throw fail();
  } finally { reader.releaseLock(); }
  if (length !== null && Number(length) !== total) throw fail();
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) { result.set(chunk, offset); offset += chunk.length; }
  return result;
}

async function avatarImage(response: Response, method: string): Promise<Response> {
  const data = await bytes(response, 'image/png', maxUpload);
  const signature = [137, 80, 78, 71, 13, 10, 26, 10];
  const view = new DataView(data.buffer);
  if (data.length < 24 || signature.some((byte, index) => data[index] !== byte) ||
      data[12] !== 73 || data[13] !== 72 || data[14] !== 68 || data[15] !== 82 ||
      view.getUint32(16) !== 768 || view.getUint32(20) !== 768) {
    throw new Error('캐릭터 이미지를 읽을 수 없습니다.');
  }
  return new Response(method === 'HEAD' ? null : data, { headers: {
    'Content-Type': 'image/png', 'Content-Length': String(data.length),
    'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
  } });
}

async function voicePreview(response: Response, method: string, range: string | null): Promise<Response> {
  const voiceId = response.headers.get('X-Voice-ID') ?? '';
  const voiceRevision = response.headers.get('X-Voice-Revision') ?? '';
  if (!id.test(voiceId) || !/^[1-9]\d*$/.test(voiceRevision) ||
      !Number.isSafeInteger(Number(voiceRevision)) || response.headers.get('X-TTS-Model') !== 'qwen-1.7b') {
    await response.body?.cancel().catch(() => {});
    throw new Error('미리 듣기 음성을 읽을 수 없습니다.');
  }
  const data = await bytes(response, 'audio/wav', maxPreview);
  const view = new DataView(data.buffer);
  if (data.length <= 44 || data[0] !== 82 || data[1] !== 73 || data[2] !== 70 || data[3] !== 70 ||
      data[8] !== 87 || data[9] !== 65 || data[10] !== 86 || data[11] !== 69 ||
      view.getUint32(4, true) !== data.length - 8) {
    throw new Error('미리 듣기 음성을 읽을 수 없습니다.');
  }
  const outputHeaders = new Headers({
    'Content-Type': 'audio/wav', 'Cache-Control': 'private, no-store',
    'X-Content-Type-Options': 'nosniff', 'Accept-Ranges': 'bytes',
    'X-Voice-ID': voiceId, 'X-Voice-Revision': voiceRevision, 'X-TTS-Model': 'qwen-1.7b',
  });
  let start = 0, end = data.length - 1, status = 200;
  if (range !== null) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(range);
    if (match && (match[1] || match[2])) {
      if (match[1]) {
        start = Number(match[1]);
        end = match[2] ? Math.min(Number(match[2]), end) : end;
      } else {
        const suffix = Number(match[2]);
        start = Number.isSafeInteger(suffix) && suffix > 0 ? Math.max(0, data.length - suffix) : NaN;
      }
    } else start = NaN;
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start > end || start >= data.length) {
      outputHeaders.set('Content-Range', 'bytes */' + data.length);
      return new Response(null, { status: 416, headers: outputHeaders });
    }
    status = 206;
    outputHeaders.set('Content-Range', `bytes ${start}-${end}/${data.length}`);
  }
  const clip = data.subarray(start, end + 1);
  outputHeaders.set('Content-Length', String(clip.length));
  return new Response(method === 'HEAD' ? null : clip, { status, headers: outputHeaders });
}

/** All upstream suffixes are constructed here, never taken from server asset URLs. */
export async function media(path: string, method: string, body: any, headers: Headers, call: MediaCall): Promise<any> {
  if (typeof path !== 'string' || path.length > 4000 || /[\\#\x00-\x20]/.test(path) ||
      !/^[A-Z]+$/.test(method)) invalid();
  const split = path.indexOf('?');
  const pathname = split === -1 ? path : path.slice(0, split);
  const rawQuery = split === -1 ? '' : path.slice(split + 1);
  if (/%(?![0-9a-f]{2})/i.test(rawQuery)) invalid();
  const query = new URLSearchParams(rawQuery);

  if (pathname === 'voices' || pathname === 'avatars') {
    if (method === 'GET') {
      queryOnly(query, []); empty(body);
      return call('/' + pathname, 'GET');
    }
    if (method === 'POST') {
      queryOnly(query, ['name']);
      const name = field(query.get('name'), 80);
      const suffix = '/' + pathname + '?name=' + encodeURIComponent(name);
      const contentType = headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() ?? '';
      if (pathname === 'voices') {
        if (contentType !== 'application/octet-stream') invalid();
        return call(suffix, 'POST', upload(body, headers, 'voice'), { 'Content-Type': contentType });
      }
      const key = headers.get('Idempotency-Key') ?? '';
      if (!imageTypes.has(contentType) || !uuid.test(key)) invalid();
      return call(suffix, 'POST', upload(body, headers, 'avatar'),
        { 'Content-Type': contentType, 'Idempotency-Key': key });
    }
  }

  if (pathname === 'voices/preferences') {
    queryOnly(query, []);
    if (method === 'GET') { empty(body); return call('/voices/preferences', 'GET'); }
    if (method === 'PUT') {
      const data = object(body), expected_version = integer(data.expected_version, 0);
      if (data.preference === null) return call('/voices/preferences', 'PUT', { expected_version, preference: null }, json);
      const preference = object(data.preference);
      if (preference.mode === 'realtime') {
        if (typeof preference.voice !== 'string' || !/^[a-z]{1,32}$/.test(preference.voice)) invalid();
        return call('/voices/preferences', 'PUT', { expected_version, preference: { mode: 'realtime', voice: preference.voice } }, json);
      }
      if (preference.mode !== 'custom' || !['qwen-1.7b', 'qwen-0.6b'].includes(preference.tts_model)) invalid();
      return call('/voices/preferences', 'PUT', { expected_version, preference: {
        mode: 'custom', voice_id: checkedId(preference.voice_id), revision: integer(preference.revision, 1),
        tts_model: preference.tts_model,
      } }, json);
    }
  }
  if (pathname === 'voices/selection') throw new Error('앱을 새로고침한 뒤 목소리 설정을 저장하세요.');

  let match = /^voices\/([0-9a-f]{32})\/preview$/.exec(pathname);
  if (match && method === 'POST') {
    queryOnly(query, ['revision']); empty(body);
    const version = revision(query.get('revision'));
    const clip = await call(`/inference/tts/voices/${match[1]}/preview?revision=${version}`, 'POST');
    if (!clip || typeof clip.handle !== 'string' || !handle.test(clip.handle) ||
        !Number.isSafeInteger(clip.expires_at) || clip.expires_at <= Date.now()) {
      throw new Error('미리 듣기 음성을 받지 못했습니다. 다시 시도해 주세요.');
    }
    return { url: '/api/v1/voices/previews/' + clip.handle, expires_at: clip.expires_at };
  }
  match = /^voices\/previews\/([0-9a-f]{48})$/.exec(pathname);
  if (match && (method === 'GET' || method === 'HEAD')) {
    queryOnly(query, []); empty(body);
    const response = await call('/inference/tts/voices/previews/' + match[1], 'GET', undefined, { Accept: 'audio/wav' }, true);
    return voicePreview(response, method, headers.get('Range'));
  }

  match = /^voices\/([0-9a-f]{32})$/.exec(pathname);
  if (match) {
    queryOnly(query, []);
    const suffix = '/voices/' + match[1];
    if (method === 'GET') { empty(body); return call(suffix, 'GET'); }
    if (method === 'PATCH') {
      return call(suffix + '?require_unselected=true', 'PATCH',
        { transcript: field(object(body).transcript, 2000) }, json);
    }
    if (method === 'DELETE') {
      if (object(body).confirm !== true) invalid();
      return call(suffix + '?require_unselected=true', 'DELETE');
    }
  }

  if (pathname === 'avatars/current' && method === 'GET') {
    queryOnly(query, []); empty(body);
    return call('/avatars/current', 'GET');
  }
  if (pathname === 'avatars/selection' && method === 'PUT') {
    queryOnly(query, []);
    const data = object(body);
    return call('/avatars/selection', 'PUT', {
      avatar_id: data.avatar_id === null ? null : checkedId(data.avatar_id),
      selection_version: integer(data.selection_version, 0),
    }, json);
  }
  match = /^avatars\/([0-9a-f]{32})\/assets\/(idle|talk_1|talk_2)\.png$/.exec(pathname);
  if (match && (method === 'GET' || method === 'HEAD')) {
    queryOnly(query, ['revision']); empty(body);
    if (query.has('revision')) revision(query.get('revision'));
    const response = await call(`/avatars/${match[1]}/assets/${match[2]}.png`, 'GET', undefined, { Accept: 'image/png' }, true);
    return avatarImage(response, method);
  }
  match = /^avatars\/([0-9a-f]{32})$/.exec(pathname);
  if (match && (method === 'GET' || method === 'DELETE')) {
    queryOnly(query, []); empty(body);
    return call('/avatars/' + match[1], method);
  }
  throw new Error('지원하지 않는 미디어 요청입니다.');
}
