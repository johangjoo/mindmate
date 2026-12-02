"""Commit schedules per saved session without consuming its P5 fact receipt.

The caller owns the transaction. The pending runner deliberately commits each
task session before the later, independent P5 memory transaction can start.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
import re
from typing import Callable
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from server.memory_lifecycle import SERVER_TIMEZONE


MAX_TASK_CONTEXT = 500
MAX_SESSIONS_PER_REQUEST = 5


class TaskProcessingConflict(ValueError):
    """A concurrent edit or invalid source must not be silently overwritten."""


def register_session(conn, user_id: str, session_id: str) -> bool:
    """Register an already-durable eligible P5 source, never promote raw-only data."""
    row = conn.execute('''INSERT INTO session_task_processing
        (session_id,user_id,session_date,enqueue_id,registered_at)
        SELECT p.session_id,p.user_id,r.session_date,p.enqueue_id,p.enqueued_at
        FROM memory_pending_sessions p JOIN raw_sessions r ON r.session_id=p.session_id
        WHERE p.session_id=%s AND p.user_id=%s AND r.user_id=p.user_id
          AND r.character_id IS NOT DISTINCT FROM p.character_id
          AND r.session_date IS NOT NULL AND p.completed_at IS NULL
        ON CONFLICT (session_id) DO NOTHING RETURNING session_id''',
        (session_id,user_id)).fetchone()
    return row is not None


def pending_count(conn, user_id: str) -> int:
    return conn.execute('''SELECT count(*) AS n FROM session_task_processing
        WHERE user_id=%s AND completed_at IS NULL''',(user_id,)).fetchone()['n']


def status(conn, user_id: str, session_id: str | None = None) -> dict:
    row=conn.execute('''SELECT session_id,completed_at,result FROM session_task_processing
        WHERE user_id=%s AND completed_at IS NOT NULL ORDER BY completed_at DESC,enqueue_id DESC LIMIT 1''',
        (user_id,)).fetchone()
    result={'pending_count':pending_count(conn,user_id),
            'last_processed_at':row['completed_at'].isoformat() if row else None,
            'last_session_id':row['session_id'] if row else None,
            'last_result':row['result'] if row else None}
    if session_id is not None:
        current=conn.execute('''SELECT completed_at,result FROM session_task_processing
            WHERE session_id=%s AND user_id=%s''',(session_id,user_id)).fetchone()
        result['session']={'session_id':session_id,
            'status':'not_registered' if current is None else 'done' if current['completed_at'] else 'pending',
            'processed_at':current['completed_at'].isoformat() if current and current['completed_at'] else None,
            'result':current['result'] if current and current['completed_at'] else None}
    return result


def managed_sessions(conn, user_id: str, session_ids: list[str]) -> set[str]:
    if not session_ids:return set()
    return {row['session_id'] for row in conn.execute('''SELECT session_id FROM session_task_processing
        WHERE user_id=%s AND session_id=ANY(%s)''',(user_id,list(session_ids))).fetchall()}


def assert_sessions_ready(conn, user_id: str, session_ids: list[str]) -> set[str]:
    if not session_ids:return set()
    rows=conn.execute('''SELECT session_id,completed_at FROM session_task_processing
        WHERE user_id=%s AND session_id=ANY(%s)''',(user_id,list(session_ids))).fetchall()
    if any(row['completed_at'] is None for row in rows):
        raise TaskProcessingConflict('Immediate schedules must finish before P5 memory consumes these sessions')
    return {row['session_id'] for row in rows}


def _snapshot(row: dict) -> dict:
    names = ('task_id','revision','title','due_date','due_time','time_precision','timezone',
             'scheduled_at','needs_clarification','status','source_session_id',
             'source_key','source_turn_index','source_quote')
    result={}
    for key in names:
        if key not in row:continue
        value=row[key]
        result[key]=(value.isoformat(timespec='minutes') if isinstance(value,time)
                     else value.isoformat() if isinstance(value,(date,datetime)) else value)
    return result


def _task_context(conn, user_id: str) -> list[dict]:
    rows = [dict(row) for row in conn.execute('''SELECT t.*,r.session_date AS origin_session_date,
            p.enqueue_id AS origin_enqueue_id
        FROM future_tasks t LEFT JOIN raw_sessions r ON r.session_id=t.source_session_id AND r.user_id=t.user_id
        LEFT JOIN memory_pending_sessions p ON p.session_id=t.source_session_id AND p.user_id=t.user_id
        WHERE t.user_id=%s ORDER BY t.task_id LIMIT %s''',(user_id,MAX_TASK_CONTEXT+1)).fetchall()]
    events = conn.execute('''SELECT DISTINCT ON (task_id) * FROM task_processing_events
        WHERE user_id=%s ORDER BY task_id,event_id DESC''',(user_id,)).fetchall()
    by_id = {row['task_id']:row for row in rows}
    for event in events:
        target = by_id.get(event['task_id'])
        if target is None:
            # A deleted task's historical event is retained as a tombstone.
            target = dict(event['task_snapshot'],task_id=event['task_id'],deleted=True)
            rows.append(target)
            by_id[event['task_id']] = target
        # Duplicate/stale observations cannot move the authoritative state forward.
        if event['action'] in ('duplicate','stale'):
            mutation = conn.execute('''SELECT * FROM task_processing_events
                WHERE user_id=%s AND task_id=%s AND action IN ('create','update','cancel','complete','deleted')
                ORDER BY event_id DESC LIMIT 1''',(user_id,event['task_id'])).fetchone()
            if mutation:
                event = mutation
            else:
                target.update(_event_revision=None,_event_date=None,_event_enqueue=None)
                continue
        target['_event_revision'] = event['new_revision']
        target['_event_date'] = event['source_session_date']
        target['_event_enqueue'] = event['source_enqueue_id']
    if len(rows)>MAX_TASK_CONTEXT:
        raise ValueError('Task context exceeds the supported limit; nothing was truncated or changed')
    for row in rows:
        row['source_session_date']=row.get('origin_session_date')
        row['last_source_session_date']=row.get('_event_date') or row.get('origin_session_date')
    return rows


def _fingerprint(rows: list[dict]) -> tuple:
    return tuple(sorted((row['task_id'],row.get('revision',0),row.get('status'),str(row.get('title')),
                         str(row.get('due_date')),str(row.get('due_time')),bool(row.get('deleted')))
                        for row in rows))


def _title(value: str) -> str:
    return re.sub(r'\s+','',value).casefold()


def _same_occurrence(a: dict, b: dict) -> bool:
    def clock(value):
        return value.strftime('%H:%M') if hasattr(value,'strftime') else str(value)[:5] if value else None
    return (_title(a['title'])==_title(b['title']) and str(a.get('due_date'))==str(b.get('due_date'))
            and clock(a.get('due_time'))==clock(b.get('due_time')))


def _historical_duplicate(conn, user_id: str, candidate: dict, current: list[dict]) -> dict | None:
    # An old appointment slot must not be recreated after the same task was
    # moved/cancelled. The current row alone no longer contains that old slot.
    clock=candidate['due_time'].strftime('%H:%M') if candidate.get('due_time') else None
    events=conn.execute('''SELECT task_id,task_snapshot FROM task_processing_events
        WHERE user_id=%s AND task_snapshot->>'due_date'=%s
          AND left(task_snapshot->>'due_time',5) IS NOT DISTINCT FROM %s
        ORDER BY event_id DESC''',(user_id,str(candidate['due_date']),clock)).fetchall()
    by_id={row['task_id']:row for row in current}
    for event in events:
        if _same_occurrence(event['task_snapshot'],candidate):
            return by_id.get(event['task_id']) or dict(event['task_snapshot'],task_id=event['task_id'],deleted=True)
    return None


def _date(value):
    return date.fromisoformat(value) if isinstance(value,str) else value


def _is_stale(session: dict, ledger: dict, task: dict) -> bool:
    prior_date = _date(task.get('_event_date') or task.get('origin_session_date'))
    prior_queue = task.get('_event_enqueue') or task.get('origin_enqueue_id') or -1
    if prior_date and (session['session_date'],ledger['enqueue_id']) < (prior_date,prior_queue):
        return True
    # Manual edits made after this conversation must win over its delayed extraction.
    event_revision = task.get('_event_revision')
    manually_changed = task.get('revision',0)>0 and (event_revision is None or event_revision!=task['revision'])
    if manually_changed and task.get('updated_at'):
        changed = task['updated_at']
        if isinstance(changed,str):changed=datetime.fromisoformat(changed)
        if (changed>ledger['registered_at'] or
                session['session_date']<changed.astimezone(ZoneInfo(SERVER_TIMEZONE)).date()):
            return True
    return False


def _event(conn, user_id, session, ledger, index, operation, action, row, old_revision=None):
    snapshot = _snapshot(row)
    snapshot['provenance'] = {
        'source_session_id': session['session_id'],
        'source_turn_index': operation['source_turn_index'],
        'source_quote': operation['source_quote'],
        'supporting_evidence': operation.get('supporting_evidence', []),
    }
    conn.execute('''INSERT INTO task_processing_events
        (user_id,source_session_id,operation_index,source_session_date,source_enqueue_id,
         source_turn_index,source_quote,action,task_id,old_revision,new_revision,task_snapshot)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (user_id,session['session_id'],index,session['session_date'],ledger['enqueue_id'],
         operation['source_turn_index'],operation['source_quote'],action,row['task_id'],
         old_revision,row.get('revision',0),Jsonb(snapshot)))


def record_task_deleted(conn, user_id: str, row: dict) -> None:
    """Call under the existing users/task edit locks, immediately before DELETE."""
    if row.get('user_id')!=user_id:
        raise ValueError('Task deletion owner mismatch')
    snap = _snapshot(row) | {'deleted':True}
    conn.execute('''INSERT INTO task_processing_events
        (user_id,source_session_id,action,task_id,old_revision,new_revision,task_snapshot)
        VALUES(%s,%s,'deleted',%s,%s,%s,%s)''',
        (user_id,row.get('source_session_id'),row['task_id'],row.get('revision',0),
         row.get('revision',0),Jsonb(snap)))


def process_session(conn, user_id: str, session_id: str, *, extract_fn: Callable | None = None,
                    now: datetime | None = None) -> dict:
    from server.memory_pending import lock_user
    from server.task_extractor import extract_task_changes, validate_task_changes, normalize_task_change, PROMPT_VERSION
    if not lock_user(conn,user_id):
        return {'status':'busy','processed':False,'session_id':session_id}
    ledger = conn.execute('''SELECT * FROM session_task_processing WHERE session_id=%s AND user_id=%s FOR UPDATE''',
                          (session_id,user_id)).fetchone()
    if ledger is None:raise ValueError('Task source is not registered for this user')
    if ledger['completed_at'] is not None:
        return {'status':'done','processed':False,'session_id':session_id,'result':ledger['result']}
    session = conn.execute('''SELECT r.session_id,r.user_id,r.character_id,r.session_date,r.transcript,
        p.enqueue_id FROM raw_sessions r JOIN memory_pending_sessions p ON p.session_id=r.session_id
        WHERE r.session_id=%s AND r.user_id=%s AND p.user_id=r.user_id
          AND p.character_id IS NOT DISTINCT FROM r.character_id''',(session_id,user_id)).fetchone()
    if session is None or session['session_date']!=ledger['session_date'] or session['enqueue_id']!=ledger['enqueue_id']:
        raise ValueError('Task source ownership/order changed')
    session=dict(session)
    previous = _task_context(conn,user_id)
    operations = (extract_fn or extract_task_changes)(session,previous)
    operations = validate_task_changes({'operations':operations},session,previous,now=now)
    # Same ordering as manual edits and reminder claims. No user row lock is held
    # during the model request. CAS checks cover every snapshot task, including
    # deletion/new-create races, before any writes can occur.
    if not conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,)).fetchone():
        raise ValueError('Unknown task owner')
    current = _task_context(conn,user_id)
    if _fingerprint(previous)!=_fingerprint(current):
        raise TaskProcessingConflict('Tasks changed during extraction; no schedule changes were saved')
    result = dict(created=0,updated=0,cancelled=0,completed=0,duplicates=0,stale=0)
    for index,operation in enumerate(operations):
        action=operation['action']
        if action=='create':
            candidate = normalize_task_change(operation, session, now=now)
            duplicate = (next((row for row in current if _same_occurrence(row,candidate)),None)
                         or _historical_duplicate(conn,user_id,candidate,current))
            if duplicate:
                _event(conn,user_id,session,ledger,index,operation,'duplicate',duplicate,duplicate.get('revision',0))
                result['duplicates']+=1
                continue
            row=conn.execute('''INSERT INTO future_tasks
                (user_id,source_session_id,character_id,title,due_date,due_time,timezone,time_precision,
                 scheduled_at,needs_clarification,source_turn_index,source_quote,source_key)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
                (user_id,session_id,session['character_id'],candidate['title'],candidate['due_date'],
                 candidate['due_time'],candidate['timezone'],candidate['time_precision'],candidate['scheduled_at'],
                 candidate['needs_clarification'],candidate['source_turn_index'],candidate['source_quote'],candidate['source_key'])).fetchone()
            result['created']+=1
            current.append(dict(row))
            _event(conn,user_id,session,ledger,index,operation,'create',row)
            continue
        target=next((row for row in current if row['task_id']==operation['target_task_id']),None)
        if target is None or target.get('deleted') or target['revision']!=operation['expected_revision']:
            raise TaskProcessingConflict('Task changed or deleted')
        if _is_stale(session,ledger,target):
            _event(conn,user_id,session,ledger,index,operation,'stale',target,target['revision'])
            result['stale']+=1
            continue
        if action=='update':
            # Validation already checked source evidence and inherited fields;
            # schedule normalization cannot require repeating the original date.
            from server.edit_api import TaskEdit
            value=TaskEdit(title=operation['title'],due_date=operation['due_date'],due_time=operation['due_time'],
                           time_precision=operation['time_precision'],status='pending',revision=target['revision'])
            # Pure validator uses injected now for tests; local schedule below
            # mirrors existing time rules without reading the wall clock again.
            zone=ZoneInfo(target['timezone'])
            scheduled=None if value.due_time is None else datetime.combine(value.due_date,value.due_time).replace(tzinfo=zone)
            if scheduled and scheduled.utcoffset()!=scheduled.replace(fold=1).utcoffset():
                raise ValueError('Ambiguous or nonexistent task time')
            current_time=(now or datetime.now(timezone.utc)).astimezone(zone)
            if value.due_date<current_time.date() or (scheduled and scheduled<=current_time):
                raise ValueError('Updated task must still be in the future')
            precision='date' if value.due_time is None else value.time_precision
            row=conn.execute('''UPDATE future_tasks SET title=%s,due_date=%s,due_time=%s,time_precision=%s,
                scheduled_at=%s,needs_clarification=%s,revision=revision+1,updated_at=NOW()
                WHERE user_id=%s AND task_id=%s AND revision=%s RETURNING *''',
                (value.title,value.due_date,value.due_time,precision,scheduled,scheduled is None,
                 user_id,target['task_id'],target['revision'])).fetchone()
            result['updated']+=1
        else:
            state='cancelled' if action=='cancel' else 'completed'
            row=conn.execute('''UPDATE future_tasks SET status=%s,revision=revision+1,updated_at=NOW()
                WHERE user_id=%s AND task_id=%s AND revision=%s RETURNING *''',
                (state,user_id,target['task_id'],target['revision'])).fetchone()
            result['cancelled' if action=='cancel' else 'completed']+=1
        if row is None:raise TaskProcessingConflict('Task revision changed')
        _event(conn,user_id,session,ledger,index,operation,action,row,target['revision'])
        current[current.index(target)]=dict(row)
    conn.execute('''UPDATE session_task_processing SET completed_at=NOW(),prompt_version=%s,result=%s
        WHERE session_id=%s AND user_id=%s AND completed_at IS NULL''',(PROMPT_VERSION,Jsonb(result),session_id,user_id))
    return {'status':'done','processed':True,'session_id':session_id,'result':result}


def process_pending_tasks(get_conn, user_id: str, *, max_sessions: int = MAX_SESSIONS_PER_REQUEST,
                          extract_fn: Callable | None = None, now: datetime | None = None) -> dict:
    if type(max_sessions) is not int or not 1<=max_sessions<=MAX_SESSIONS_PER_REQUEST:
        raise ValueError('Invalid immediate task batch limit')
    processed=[]
    counts=dict(created=0,updated=0,cancelled=0,completed=0,duplicates=0,stale=0)
    for _ in range(max_sessions):
        with get_conn() as conn:
            row=conn.execute('''SELECT session_id FROM session_task_processing
                WHERE user_id=%s AND completed_at IS NULL ORDER BY session_date,enqueue_id LIMIT 1''',(user_id,)).fetchone()
            if row is None:break
            result=process_session(conn,user_id,row['session_id'],extract_fn=extract_fn,now=now)
            if result['status']=='busy':
                return {'status':'busy','processed':processed,'remaining':pending_count(conn,user_id),'counts':counts}
            if result['processed']:
                processed.append(result)
                for key in counts:counts[key]+=result['result'][key]
    with get_conn() as conn:
        remaining=pending_count(conn,user_id)
    return {'status':'done' if not remaining else 'remaining','processed':processed,'remaining':remaining,'counts':counts}
