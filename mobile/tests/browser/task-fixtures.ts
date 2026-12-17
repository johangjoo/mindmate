type Row = { task_id: number; status: string; due_date: string | null; due_time?: string | null; scheduled_at: string | null; timezone: string };

// Mock the server-owned buckets. Unbucketed requests retain the legacy feed.
export function taskPage<T extends Row>(url: URL, rows: T[], now = new Date()): T[] {
  const bucket = url.searchParams.get('bucket');
  if (!bucket) return rows;
  const expired = (row: T) => {
    if (row.scheduled_at) return Date.parse(row.scheduled_at) <= +now;
    const parts = new Intl.DateTimeFormat('en-CA', { timeZone: row.timezone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(now);
    const today = ['year', 'month', 'day'].map(key => parts.find(part => part.type === key)?.value).join('-');
    return !!row.due_date && row.due_date < today;
  };
  const selected = rows.filter(row => row.status === 'pending' && !!row.due_date && expired(row) === (bucket === 'pending_overdue'));
  selected.sort((a, b) => ((a.due_date || '').localeCompare(b.due_date || '') ||
    (a.due_time || '99').localeCompare(b.due_time || '99') || a.task_id - b.task_id) * (bucket === 'pending_overdue' ? -1 : 1));
  const offset = Number(url.searchParams.get('offset') || 0);
  const limit = Number(url.searchParams.get('limit') || 100);
  return selected.slice(offset, offset + limit);
}
