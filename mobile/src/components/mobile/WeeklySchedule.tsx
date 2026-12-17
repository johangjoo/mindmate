import { Fragment } from 'react';
import type { WeeklyDay } from '../../mobile-types';
import { DAY_ORDER, DAY_NAMES, clock, effectiveWindows } from '../../utils/schedule';

export function WeeklySchedule({ week, onChange, disabled }: { week: WeeklyDay[]; onChange: (week: WeeklyDay[]) => void; disabled: boolean }) {
  const change = (day: number, update: (old: WeeklyDay) => WeeklyDay) => onChange(week.map(d => d.day === day ? update(d) : d));
  const count = week.reduce((n, d) => n + (d.enabled ? d.hours.length : 0), 0);
  const byDay = new Map(week.map(d => [d.day, d]));
  return <div className="weekly-editor">
    <div className="schedule-intro"><strong>알림을 허용할 시간</strong><span>주 {count}시간 선택</span></div>
    <p className="small muted">요일 ON/OFF · 한 칸 1시간</p>
    <div className="schedule-legend"><span><i className="selected"/>허용</span><span><i/>허용 안 함</span><span>요일 OFF 시 선택 시간 유지</span></div>
    <div className="schedule-scroll" tabIndex={0} role="region" aria-label="요일별 알림 허용 시간표">
      <div className="schedule-grid">
        <div className="schedule-corner">시간</div>
        {DAY_ORDER.map(day => <button type="button" key={day} className="schedule-day" role="switch" aria-label={`${DAY_NAMES[day]}요일 알림`} aria-checked={byDay.get(day)!.enabled} disabled={disabled}
          onClick={() => change(day, d => ({ ...d, enabled: !d.enabled }))}><strong>{DAY_NAMES[day]}</strong><small>{byDay.get(day)!.enabled ? 'ON' : 'OFF'}</small></button>)}
        {Array.from({ length: 24 }, (_, hour) => <Fragment key={hour}>
          <div className="schedule-hour">{String(hour).padStart(2, '0')}<small>시</small></div>
          {DAY_ORDER.map(day => {
            const d = byDay.get(day)!, selected = d.hours.includes(hour);
            return <button key={day} type="button" className={`schedule-cell ${selected ? 'chosen' : ''} ${d.enabled ? '' : 'day-off'}`}
              aria-label={`${DAY_NAMES[day]}요일 ${clock(hour)}부터 ${clock(hour + 1)}까지`} aria-pressed={d.enabled && selected} disabled={disabled}
              title={`${DAY_NAMES[day]}요일 ${clock(hour)} — ${clock(hour + 1)}${!d.enabled && selected ? ' · 요일 꺼짐' : ''}`}
              onClick={() => change(day, old => ({ ...old, enabled: true,
                hours: selected && old.enabled ? old.hours.filter(h => h !== hour) : [...new Set([...old.hours, hour])].sort((a, b) => a - b) }))}>
              <span aria-hidden="true">{selected ? (d.enabled ? '✓' : '·') : ''}</span>
            </button>;
          })}
        </Fragment>)}
        <div className="schedule-end">24시</div>
      </div>
    </div>
    <p className="small muted">23시 칸: 다음 날 00시까지 · 시간 선택 시 해당 요일 ON</p>
    <div className="row wrap schedule-tools"><button type="button" disabled={disabled} onClick={() => onChange(week.map(d => ({ ...d, enabled: true, hours: Array.from({ length: 24 }, (_, h) => h) })))}>모든 시간 선택</button><button type="button" disabled={disabled} onClick={() => onChange(week.map(d => ({ ...d, enabled: false, hours: [] })))}>모두 비우기</button></div>
    <details><summary>선택한 시간 확인</summary><ul className="schedule-summary">{DAY_ORDER.map(day => {
      const d = byDay.get(day)!; const intervals = effectiveWindows([d]);
      return <li key={day}><b>{DAY_NAMES[day]}</b><span>{!d.enabled ? '꺼짐' : !intervals.length ? '선택한 시간 없음' : intervals.map(w => `${w.start} — ${w.end}`).join(', ')}</span></li>;
    })}</ul></details>
  </div>;
}
