import { useCallback, useEffect, useState } from 'react';

export class RequestError extends Error {
  constructor(message: string, public status: number, public code?: string) { super(message); }
}
export async function request<T>(path: string, options: { method?: string; body?: unknown; signal?: AbortSignal; contentType?: string; idempotencyKey?: string; expectedAccount?: string } = {}): Promise<T> {
  const binary = options.body instanceof Blob ? options.body : null;
  const body = binary ? await binary.arrayBuffer() : JSON.stringify(options.body);
  const response = await fetch('/api/v1/' + path, {
    method: options.method ?? 'GET', credentials: 'same-origin', cache: 'no-store', signal: options.signal,
    headers: { 'X-Mindmate-Request': '1', ...(body === undefined ? {} : { 'Content-Type': binary ? (options.contentType ?? 'application/octet-stream') : 'application/json' }),
      ...(options.idempotencyKey ? { 'Idempotency-Key': options.idempotencyKey } : {}),
      ...(options.expectedAccount ? { 'X-Mindmate-Account': options.expectedAccount } : {}) },
    body,
  });
  let payload;
  try { payload = await response.json(); } catch { throw new RequestError('서버 응답을 읽을 수 없습니다.', response.status); }
  if (!response.ok || payload.success !== true) {
    if (response.status === 401 && !['auth/login', 'auth/default'].includes(path)) window.dispatchEvent(new Event('mindmate:auth-expired'));
    throw new RequestError(payload.message || '요청을 처리하지 못했습니다.', response.status, payload.code);
  }
  return payload.data as T;
}
export function message(error: unknown) {
  return error instanceof RequestError ? error.message : '연결을 확인한 뒤 다시 시도해 주세요.';
}
export function useResource<T>(path: string | null) {
  const [result, setResult] = useState<{ path: string; version: number; data: T } | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(!!path);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion(v => v + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    setResult(null); setError(''); setLoading(!!path);
    if (path) request<T>(path, { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setResult({ path, version, data: value });
    }).catch(err => {
      if (!controller.signal.aborted) setError(message(err));
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [path, version]);
  // A tab/path change renders before the effect cleans up the previous request.
  // Never expose facts as sessions (or an earlier refresh as the new result).
  const data = result?.path === path && result?.version === version ? result.data : null;
  return { data, error, loading, reload };
}
