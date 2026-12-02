"""Shared deterministic rules. The server owns schedules; the VLM owns observations."""
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import hashlib
import json


def aware(value):
    result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('timezone required')
    return result


def allowed(settings, now):
    if not settings.get('enabled'):
        return False
    if settings.get('pause_until') and now < aware(settings['pause_until']):
        return False
    local = now.astimezone(ZoneInfo(settings['timezone']))
    day, minute = (local.weekday() + 1) % 7, local.hour * 60 + local.minute
    for window in settings['windows']:
        start, end = [int(t[:2]) * 60 + int(t[3:]) for t in (window['start'], window['end'])]
        if start < end and day == window['day'] and start <= minute < end:
            return True
        if start > end and ((day == window['day'] and minute >= start) or
                            (day == (window['day'] + 1) % 7 and minute < end)):
            return True
    return False


def task_window(task):
    if task.get('status') != 'pending' or not task.get('due_date'):
        raise ValueError('not a dated pending task')
    zone = ZoneInfo(task['timezone'])
    day = date.fromisoformat(str(task['due_date']))
    if task.get('scheduled_at'):
        end = aware(task['scheduled_at']).astimezone(timezone.utc)
        return end - timedelta(hours=48), end
    if task.get('due_time'):
        raise ValueError('unresolved timestamp')
    # Date-only stays date-only: these are notification boundaries, not appointment times.
    return (datetime.combine(day - timedelta(days=2), time(), zone),
            datetime.combine(day + timedelta(days=1), time(), zone))


def task_version(task):
    fields = {k: task.get(k) for k in ('task_id', 'title', 'due_date', 'due_time',
              'scheduled_at', 'timezone', 'status', 'revision', 'updated_at')}
    # Preserve existing fingerprints for ordinary tasks and existing delivery claims.
    if task.get('reminder_not_before'):
        fields['reminder_not_before'] = task['reminder_not_before']
    if task.get('delete_after_delivery'):
        fields['delete_after_delivery'] = True
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


def candidate(task, now):
    try:
        start, end = task_window(task)
        if task.get('reminder_not_before'):
            start = max(start, aware(task['reminder_not_before']))
        if not start <= now < end:
            return None
        version = task_version(task)
        return dict(kind='reminder', task_id=task['task_id'], title=task['title'], due_date=str(task['due_date']),
                    due_time=str(task['due_time']) if task.get('due_time') else None,
                    timezone=task['timezone'], revision=task.get('revision', 0), version=version,
                    reminder_start_at=start.isoformat(), expires_at=end.isoformat())
    except (ValueError, TypeError, KeyError, ZoneInfoNotFoundError):
        return None


def followup_version(task):
    """A new purpose must not change or reuse the old reminder claim identity."""
    return hashlib.sha256(('followup:v1:' + task_version(task)).encode()).hexdigest()

def followup_window(task):
    # Validate status, resolved date/time and zone using the existing rules.
    task_window(task)
    zone = ZoneInfo(task['timezone'])
    day = date.fromisoformat(str(task['due_date']))
    start = datetime.combine(day + timedelta(days=1), time(9), zone)
    return start, start + timedelta(days=7)

def followup_candidate(task, now):
    try:
        start, end = followup_window(task)
        if not start <= now < end or task.get('delete_after_delivery'):
            return None
        return dict(kind='followup', task_id=task['task_id'], title=task['title'],
                    due_date=str(task['due_date']), due_time=str(task['due_time']) if task.get('due_time') else None,
                    timezone=task['timezone'], revision=task.get('revision',0), version=followup_version(task),
                    reminder_start_at=start.isoformat(), expires_at=end.isoformat())
    except (ValueError, TypeError, KeyError, ZoneInfoNotFoundError):
        return None

def mobile_notice_window(task):
    """Fallback delivery boundaries, never invented appointment times."""
    _, end = task_window(task)
    if task.get('scheduled_at'):
        start = end - timedelta(minutes=30)
    else:
        zone = ZoneInfo(task['timezone'])
        start = datetime.combine(date.fromisoformat(str(task['due_date'])), time(20), zone)
    if task.get('reminder_not_before'):
        start = max(start, aware(task['reminder_not_before']))
    return start, end


def reminder_text(task, now):
    day = date.fromisoformat(task['due_date'])
    offset = (day - now.astimezone(ZoneInfo(task['timezone'])).date()).days
    label = {0: '오늘', 1: '내일', 2: '모레'}.get(offset, f'{day.month}월 {day.day}일')
    clock = task.get('due_time')
    if clock:
        label += f' {int(clock[:2])}시 {int(clock[3:5])}분'
    if task.get('kind') == 'followup':
        return f'{label} {task["title"]} 일정은 어떻게 됐어? 완료했거나 일정이 바뀌었으면 알려 줘.'
    question = '이 일은 다 했어?' if offset == 0 else '준비는 잘 되고 있어?'
    return f'맞다, {label} {task["title"]} 일정이 있어. {question}'
