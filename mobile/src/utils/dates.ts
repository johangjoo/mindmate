import type { Task } from '../mobile-types';
export function dateInZone(value = new Date(), timezone?: string) {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(value);
  return ['year', 'month', 'day'].map(key => parts.find(p => p.type === key)?.value).join('-');
}
export function timestamp(value: string | null) {
  if (!value) return '아직 확인되지 않음';
  const date = new Date(value);
  return Number.isNaN(+date) ? '시각 확인 필요' : new Intl.DateTimeFormat('ko-KR', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}
export function taskWhen(task: Task) {
  return (task.due_date || '') + (task.due_time ? ' · ' + task.due_time.slice(0, 5) : '');
}
// Find the next local calendar-day boundary, including timezone/DST changes.
export function tomorrowInZone(timezone: string, now = new Date()) {
  const today = dateInZone(now, timezone);
  let low = +now, high = low + 30 * 60 * 60 * 1000;
  while (high - low > 1000) {
    const mid = Math.floor((low + high) / 2);
    if (dateInZone(new Date(mid), timezone) === today) low = mid; else high = mid;
  }
  return new Date(Math.ceil(high / 1000) * 1000).toISOString();
}
