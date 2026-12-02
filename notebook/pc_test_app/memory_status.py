"""Pure, allowlisted notebook receipts for raw, task and P5 processing.

Wire task counts currently require all six counters from the supplied T111
contract. Aggregate task counts/remaining and last_result are never evidence
for one session. This module performs no transport, retries or persistence.
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from src.memory_server_client import validate_task_processing


_WIRE_COUNTS = ('created', 'updated', 'cancelled', 'completed', 'duplicates', 'stale')
_VISIBLE_COUNTS = _WIRE_COUNTS[:4]
_TASK_STATES = {'pending', 'done', 'busy', 'remaining', 'not_registered', 'unknown'}


def _integer(value):
    return type(value) is int and value >= 0


def _uuid(value):
    if not isinstance(value, str) or len(value) not in (32, 36):
        return None
    try:
        parsed = UUID(value)
        spelling = parsed.hex if len(value) == 32 else str(parsed)
        # The DB uses the exact string, including legacy spelling and case.
        return value if value.lower() == spelling else None
    except ValueError:
        return None


def _operation(value):
    if not _integer(value):
        raise ValueError('Invalid memory operation identifier')
    return value


def _tasks(status, session_id=None, counts=None):
    return dict(status=status, session_id=session_id, counts=counts, remaining=None)


def _state(status, operation_id, stage):
    return dict(schema=2, status=status, operation_id=_operation(operation_id), session_id=None,
                raw=dict(status=stage), tasks=_tasks(stage),
                memory=dict(status=stage, pending_count=None))


def initial_status(operation_id=0):
    return _state('idle', operation_id, 'idle')


def saving_status(operation_id):
    return _state('saving', operation_id, 'pending')


def _counts(result, *, wire=True):
    fields = _WIRE_COUNTS if wire else _VISIBLE_COUNTS
    if not isinstance(result, dict) or any(not _integer(result.get(key)) for key in fields):
        return None
    return {key: result[key] for key in _VISIBLE_COUNTS}


def _aware_timestamp(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


def _task_processing(value, session_id):
    unknown = _tasks('unknown', session_id)
    value = validate_task_processing(value)
    if value is None:
        return unknown
    matches = [row for row in value['processed'] if row['session_id'] == session_id]
    if matches:
        # The shared validator checks duplicate IDs, all six counts and sums.
        counts = {key: matches[0]['result'][key] for key in _VISIBLE_COUNTS}
        return _tasks('done', session_id, counts)
    # A completed aggregate with no matching receipt does not prove completion.
    if value['status'] in ('busy', 'remaining'):
        return _tasks(value['status'], session_id)
    return unknown


def _acknowledged(state, session_id):
    state['session_id'] = session_id
    state['raw'] = dict(status='saved')
    state['tasks'] = _tasks('unknown', session_id)


def normalize_result(result, operation_id):
    state = _state('result', operation_id, 'unknown')
    if not isinstance(result, dict):
        return state
    session_id = _uuid(result.get('session_id'))
    queue = result.get('memory_queue')
    if session_id is None or not isinstance(queue, dict) or type(queue.get('enqueued')) is not bool:
        return state
    _acknowledged(state, session_id)
    extraction = result.get('extract_result')
    if isinstance(extraction, dict):
        state['tasks'] = _task_processing(extraction.get('task_processing'), session_id)
    if not queue['enqueued']:
        state['memory'] = dict(status='not_queued', pending_count=None)
    elif isinstance(extraction, dict):
        status = extraction.get('status')
        count = extraction.get('pending_count')
        if status in ('waiting', 'saved') and (count is None or _integer(count)):
            state['memory'] = dict(status=status, pending_count=count)
    return state


def normalize_processing_error(raw_saved, session_id, task_processing, processing_detail,
                               status_code, operation_id):
    """Use explicit verified ACK/task evidence; error text/code proves no success."""
    state = _state('result', operation_id, 'unknown')
    identifier = _uuid(session_id)
    if raw_saved is True and identifier is not None:
        _acknowledged(state, identifier)
        state['tasks'] = _task_processing(task_processing, identifier)
    return state


def _safe_current(current):
    """Project only our snapshot fields; never copy arbitrary response metadata."""
    if not isinstance(current, dict) or type(current.get('schema')) is not int or current['schema'] != 2:
        return _state('result', 0, 'unknown')
    operation = current.get('operation_id')
    if not _integer(operation):
        return _state('result', 0, 'unknown')
    if current.get('status') == 'idle':
        return initial_status(operation)
    if current.get('status') == 'saving':
        return saving_status(operation)
    state = _state('result', operation, 'unknown')
    if current.get('status') != 'result':
        return state
    session_id = _uuid(current.get('session_id'))
    raw = current.get('raw')
    if session_id is None or not isinstance(raw, dict) or raw.get('status') != 'saved':
        return state
    _acknowledged(state, session_id)
    tasks = current.get('tasks')
    if isinstance(tasks, dict) and tasks.get('session_id') == session_id:
        status = tasks.get('status')
        if isinstance(status, str) and status in _TASK_STATES:
            counts = _counts(tasks.get('counts'), wire=False) if status == 'done' else None
            state['tasks'] = _tasks(status if status != 'done' or counts is not None else 'unknown',
                                    session_id, counts)
    memory = current.get('memory')
    if isinstance(memory, dict):
        status, count = memory.get('status'), memory.get('pending_count')
        if status in ('pending', 'waiting', 'saved', 'not_queued', 'unknown') and (count is None or _integer(count)):
            state['memory'] = dict(status=status, pending_count=count)
    return state


def recover_task_status(current, body):
    """Merge one correlated read-only GET receipt without downgrading task done.

    The caller owns operation/account fencing and transport. Global status and
    last_result are intentionally ignored, including any aggregate pending count.
    """
    state = _safe_current(current)
    if state['raw']['status'] != 'saved' or state['tasks']['status'] == 'done':
        return state
    session = body.get('session') if isinstance(body, dict) else None
    if not isinstance(session, dict) or session.get('session_id') != state['session_id']:
        return state
    state['tasks'] = _tasks('unknown', state['session_id'])
    status = session.get('status')
    if status == 'done':
        counts = _counts(session.get('result'))
        if counts is not None and _aware_timestamp(session.get('processed_at')):
            state['tasks'] = _tasks('done', state['session_id'], counts)
    elif status in ('pending', 'not_registered') and session.get('result') is None and session.get('processed_at') is None:
        state['tasks'] = _tasks(status, state['session_id'])
    return state
