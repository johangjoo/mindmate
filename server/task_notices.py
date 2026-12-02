"""Durable mobile fallback notices and eligibility for one overdue question.

Only schedule/receipt state is inspected. Nothing here completes a task, claims
robot playback, invokes a model, or sends a network push.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from proactive.policy import PUSH_DISPATCH_GRACE, aware, followup_candidate, followup_window, mobile_notice_window, task_version, task_window


class _ReconciliationStopped(Exception):
    pass


def _check_stop(stop_event):
    if stop_event is not None and stop_event.is_set():
        raise _ReconciliationStopped()


def activation_at(conn):
    row = conn.execute('SELECT activated_at FROM task_notice_policy WHERE singleton=TRUE').fetchone()
    if row is None:
        raise ValueError('Task notice activation is not initialized')
    return row['activated_at']


def rollout_eligible(task, activated_at):
    """Exclude untouched tasks already expired at rollout, not existing future plans.

    The activation boundary stays fixed, so a plan that was still upcoming at
    rollout remains eligible for its later overdue followup without a new edit.
    """
    if any(task.get(key) and aware(task[key]) >= activated_at for key in ('created_at','updated_at')):
        return True
    try:
        _, deadline = task_window(task)
        return deadline > activated_at
    except (ValueError,TypeError,KeyError):
        return False


def pending_updates(conn, user_id):
    return conn.execute('''SELECT EXISTS(SELECT 1 FROM session_task_processing
        WHERE user_id=%s AND completed_at IS NULL) AS blocked''', (user_id,)).fetchone()['blocked']


def completed_reminders(conn, user_id):
    return {(r['task_id'],r['task_version']) for r in conn.execute('''SELECT task_id,task_version
        FROM reminder_deliveries WHERE user_id=%s AND notice_kind='reminder' AND status='completed' ''',
        (user_id,)).fetchall()}


def robot_is_speaking(conn, user_id, notice, now):
    # A lost terminal receipt should not suppress a phone reminder forever.
    return conn.execute('''SELECT EXISTS (SELECT 1 FROM reminder_deliveries
        WHERE user_id=%s AND task_id=%s AND task_version=%s AND notice_kind='reminder'
          AND status='playing' AND occurred_at>%s AND occurred_at<=%s) AS playing''',
        (user_id,notice['task_id'],notice['task_version'],now-timedelta(seconds=90),now)).fetchone()['playing']


def followup_candidates(conn, user_id, tasks, now):
    if pending_updates(conn, user_id):
        return []
    cutoff = activation_at(conn)
    completed = completed_reminders(conn, user_id)
    return [c for task in tasks if rollout_eligible(task,cutoff)
            and (task['task_id'],task_version(task)) not in completed
            and (c := followup_candidate(task,now))]


def _settings(conn, user_id):
    row = conn.execute('SELECT body FROM proactive_settings WHERE user_id=%s',(user_id,)).fetchone()
    return row['body'] if row else {'enabled':False}


def reconcile_user(conn, user_id, *, now=None, stop_event=None):
    """Called in its own transaction; queue at most one notice per occurrence."""
    now = now or datetime.now(timezone.utc)
    _check_stop(stop_event)
    if not conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,)).fetchone():
        return []
    _check_stop(stop_event)
    if pending_updates(conn,user_id):
        return []
    settings = _settings(conn,user_id)
    today = now.astimezone(ZoneInfo(settings['timezone'])).date() if settings.get('enabled') else None
    cutoff = activation_at(conn)
    completed = completed_reminders(conn,user_id)
    tasks = conn.execute('''SELECT * FROM future_tasks WHERE user_id=%s AND status='pending'
        AND NOT delete_after_delivery AND ((scheduled_at IS NULL AND due_date=%s) OR
          (scheduled_at IS NOT NULL AND greatest(scheduled_at,reminder_not_before)>%s
           AND greatest(scheduled_at,reminder_not_before)<=%s))''',
        (user_id, today, now-PUSH_DISPATCH_GRACE, now)).fetchall()
    created = []
    for task in tasks:
        _check_stop(stop_event)
        if not rollout_eligible(task,cutoff):
            continue
        version = task_version(task)
        if (task['task_id'],version) in completed:
            continue
        try:
            window = mobile_notice_window(task, settings)
            if not window:
                continue
            start, end = window
            _, expires = followup_window(task)
        except (ValueError,TypeError,KeyError):
            continue
        if not start <= now < end:
            continue
        row = conn.execute('''INSERT INTO task_mobile_notices(notice_id,user_id,task_id,task_version,title,
            due_date,due_time,timezone,available_at,send_before_at,expires_at,created_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(user_id,task_id,task_version) DO UPDATE
            SET available_at=EXCLUDED.available_at,send_before_at=EXCLUDED.send_before_at
            WHERE (task_mobile_notices.available_at,task_mobile_notices.send_before_at)
                IS DISTINCT FROM (EXCLUDED.available_at,EXCLUDED.send_before_at)
            RETURNING notice_id''',
            (uuid4().hex,user_id,task['task_id'],version,task['title'],task['due_date'],task['due_time'],
             task['timezone'],start,end,expires,now)).fetchone()
        if row:created.append(row['notice_id'])
    return created


def _worker_timeouts(conn):
    # Transaction-local: do not change API requests or pooled connection defaults.
    conn.execute("SET LOCAL lock_timeout = '1500ms'")
    conn.execute("SET LOCAL statement_timeout = '5000ms'")


def reconcile(get_conn, *, now=None, max_users=100, after_user=None, stop_event=None):
    if type(max_users) is not int or not 1 <= max_users <= 1000:
        raise ValueError('Invalid task notice user page size')
    now = now or datetime.now(timezone.utc)
    result={'users':0,'created':0,'failed':0,'next_cursor':after_user,'stopped':False}
    if stop_event is not None and stop_event.is_set():
        return dict(result,stopped=True)
    with get_conn() as conn:
        _worker_timeouts(conn)
        if stop_event is not None and stop_event.is_set():
            return dict(result,stopped=True)
        utc_day = now.astimezone(timezone.utc).date()
        # A date-only task can be due on any of three local dates around UTC.
        # Limit scans to those dates and to timed tasks whose send interval is open.
        users = conn.execute('''SELECT DISTINCT t.user_id FROM future_tasks t
            WHERE t.status='pending' AND NOT t.delete_after_delivery
              AND ((t.scheduled_at IS NULL AND t.due_date BETWEEN %s AND %s) OR
                  (t.scheduled_at IS NOT NULL AND greatest(t.scheduled_at,t.reminder_not_before)>%s
                   AND greatest(t.scheduled_at,t.reminder_not_before)<=%s))
              AND (%s::text IS NULL OR t.user_id>%s)
            ORDER BY t.user_id LIMIT %s''',(utc_day-timedelta(days=1), utc_day+timedelta(days=1),
                now-PUSH_DISPATCH_GRACE, now, after_user,after_user,max_users)).fetchall()
    for row in users:
        if stop_event is not None and stop_event.is_set():
            return dict(result,stopped=True)
        try:
            with get_conn() as conn:
                _worker_timeouts(conn)
                if stop_event is not None and stop_event.is_set():
                    return dict(result,stopped=True)
                created=len(reconcile_user(conn,row['user_id'],now=now,stop_event=stop_event))
            result['created']+=created  # Count only after a successful commit.
        except _ReconciliationStopped:
            # The interrupted user's partial notices roll back; resume from the
            # previously finished account instead of skipping unfinished work.
            return dict(result,stopped=True)
        except Exception:
            # This user's transaction is rolled back before advancing. Retry on
            # a later wrapped page; never let one locked account starve others.
            result['failed']+=1
        result['users']+=1
        result['next_cursor']=row['user_id']
    if stop_event is not None and stop_event.is_set():
        return dict(result,stopped=True)
    if len(users)<max_users:
        result['next_cursor']=None
    return result


def current_notice(conn, user_id, notice_id, *, now=None, for_send=False):
    """Read fresh validity; senders must hold the user's row lock through claim."""
    now = now or datetime.now(timezone.utc)
    notice = conn.execute('SELECT * FROM task_mobile_notices WHERE user_id=%s AND notice_id=%s',
                          (user_id,notice_id)).fetchone()
    if not notice or not notice['available_at'] <= now < notice['expires_at']:
        return None
    task = conn.execute('SELECT * FROM future_tasks WHERE user_id=%s AND task_id=%s',
                        (user_id,notice['task_id'])).fetchone()
    if not task or task.get('status')!='pending' or task_version(task)!=notice['task_version']:
        return None
    if not rollout_eligible(task,activation_at(conn)):
        return None
    if for_send:
        window = mobile_notice_window(task, _settings(conn,user_id))
        # Old pre-deadline notices and superseded weekly slots must never send.
        if (window != (notice['available_at'], notice['send_before_at']) or
                now >= notice['send_before_at'] or pending_updates(conn,user_id) or
                (task['task_id'],notice['task_version']) in completed_reminders(conn,user_id) or
                robot_is_speaking(conn,user_id,notice,now)):
            return None
    return dict(notice,kind='last_chance')


def list_notices(conn, user_id, *, now=None, limit=100):
    now = now or datetime.now(timezone.utc)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid task notice limit')
    items=[]
    cursor_time=cursor_id=None
    while len(items)<limit:
        # Retired versions can dominate the newest rows; paginate until enough
        # current versions are found rather than truncating before validation.
        rows=conn.execute('''SELECT n.notice_id,n.created_at FROM task_mobile_notices n
            JOIN future_tasks t ON t.task_id=n.task_id AND t.user_id=n.user_id AND t.status='pending'
            WHERE n.user_id=%s AND n.expires_at>%s
              AND (%s::timestamptz IS NULL OR (n.created_at,n.notice_id)<(%s,%s))
            ORDER BY n.created_at DESC,n.notice_id DESC LIMIT 100''',
            (user_id,now,cursor_time,cursor_time,cursor_id)).fetchall()
        for row in rows:
            notice=current_notice(conn,user_id,row['notice_id'],now=now)
            if notice:
                items.append({k:notice[k] for k in ('notice_id','task_id','task_version','kind','title','due_date',
                    'due_time','timezone','created_at','send_before_at','expires_at','seen_at','dismissed_at')})
                if len(items)>=limit:break
        if len(rows)<100:break
        cursor_time,cursor_id=rows[-1]['created_at'],rows[-1]['notice_id']
    return {'server_time':now,'items':items,
            'unseen_count':sum(not i['seen_at'] and not i['dismissed_at'] for i in items)}


def acknowledge(conn, user_id, notice_id, *, now=None, dismiss=False):
    now = now or datetime.now(timezone.utc)
    conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,))
    row=conn.execute('SELECT * FROM task_mobile_notices WHERE user_id=%s AND notice_id=%s FOR UPDATE',
                     (user_id,notice_id)).fetchone()
    if row is None:raise KeyError('notice missing')
    field='dismissed_at' if dismiss else 'seen_at'
    if row[field]:
        return {key:row[key] for key in ('notice_id','seen_at','dismissed_at')}
    if current_notice(conn,user_id,notice_id,now=now) is None:
        raise ValueError('notice changed or expired')
    # field is selected only by the internal boolean, never interpolated input.
    return conn.execute(f'''UPDATE task_mobile_notices SET {field}=%s WHERE user_id=%s AND notice_id=%s
        RETURNING notice_id,seen_at,dismissed_at''',(now,user_id,notice_id)).fetchone()


def mark_seen(conn, user_id, notice_id, *, now=None):
    return acknowledge(conn,user_id,notice_id,now=now)


def dismiss(conn, user_id, notice_id, *, now=None):
    return acknowledge(conn,user_id,notice_id,now=now,dismiss=True)
