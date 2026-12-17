import type { TaskProcessingStatus } from '../src/mobile-types';

const resultKeys = ['created', 'updated', 'cancelled', 'completed', 'duplicates', 'stale'] as const;
const count = (value: unknown): value is number => Number.isSafeInteger(value) && (value as number) >= 0;
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);

// Only global read-only progress is exposed. Session IDs, model output and
// arbitrary upstream metadata do not belong in the mobile status response.
export function taskProcessingStatus(value: unknown): TaskProcessingStatus | null {
  if (!record(value) || !count(value.pending_count)) return null;
  const { last_processed_at, last_session_id, last_result } = value;
  if (last_processed_at === null && last_session_id === null && last_result === null) {
    return { pending_count: value.pending_count, last_processed_at: null, last_result: null };
  }
  if (typeof last_processed_at !== 'string' ||
      !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(last_processed_at) ||
      !Number.isFinite(Date.parse(last_processed_at)) || typeof last_session_id !== 'string' ||
      !/^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i.test(last_session_id) ||
      !record(last_result) || resultKeys.some(key => !count(last_result[key]))) return null;
  return { pending_count: value.pending_count, last_processed_at,
    last_result: Object.fromEntries(resultKeys.map(key => [key, last_result[key]])) as NonNullable<TaskProcessingStatus['last_result']> };
}
