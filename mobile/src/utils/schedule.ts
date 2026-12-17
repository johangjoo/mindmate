import type { ProactiveSettings, WeeklyDay } from '../mobile-types';

export const DAY_ORDER = [1, 2, 3, 4, 5, 6, 0];
export const DAY_NAMES = ['일', '월', '화', '수', '목', '금', '토'];
export const emptyWeek = (): WeeklyDay[] => Array.from({ length: 7 }, (_, day) => ({ day, enabled: false, hours: [] }));
export const clock = (hour: number) => `${String(hour).padStart(2, '0')}:00`;

export function effectiveWindows(week: WeeklyDay[]) {
  const windows: ProactiveSettings['windows'] = [];
  for (const day of week) {
    if (!day.enabled) continue;
    const hours = [...day.hours].sort((a, b) => a - b);
    for (let i = 0; i < hours.length;) {
      const start = hours[i]; let end = start; i++;
      while (i < hours.length && hours[i] === end + 1) end = hours[i++];
      windows.push({ day: day.day, start: clock(start), end: clock(end + 1) });
    }
  }
  return windows;
}

export function normalizeSettings(value: ProactiveSettings): ProactiveSettings {
  if (value.weekly_schedule) return { ...value, weekly_schedule: value.weekly_schedule.map(d => ({ ...d, hours: [...d.hours] })) };
  // Never silently widen existing minute-level windows to a full hour.
  if (value.windows.some(w => !w.start.endsWith(':00') || !w.end.endsWith(':00'))) return value;
  const week = emptyWeek();
  for (const w of value.windows) {
    const a = Number(w.start.slice(0, 2)), b = Number(w.end.slice(0, 2));
    const end = b > a ? b : b + 24;
    for (let h = a; h < end; h++) {
      const day = week[(w.day + Math.floor(h / 24)) % 7];
      day.enabled = true;
      if (!day.hours.includes(h % 24)) day.hours.push(h % 24);
    }
  }
  week.forEach(d => d.hours.sort((a, b) => a - b));
  return { ...value, weekly_schedule: week, windows: effectiveWindows(week) };
}

export function withWeek(value: ProactiveSettings, week: WeeklyDay[]): ProactiveSettings {
  return { ...value, weekly_schedule: week, windows: effectiveWindows(week) };
}
