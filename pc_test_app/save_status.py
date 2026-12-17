"""Public, transcript-free status for the current conversation's save receipt."""
from datetime import datetime
from uuid import UUID


def empty_status(stage='idle'):
    return dict(raw=stage,tasks=stage,memory=stage,pending_count=None,
                task_counts=None,message='')


def _counts(result):
    if not isinstance(result,dict):
        return None
    keys={'create':'created','update':'updated','cancel':'cancelled','complete':'completed'}
    required=(*keys.values(),'duplicates','stale')
    if not all(type(result.get(key)) is int and result[key]>=0 for key in required):
        return None
    return {label:result[key] for label,key in keys.items()}


def task_receipt(state, payload, session_id):
    """An aggregate 'done' or another conversation's receipt proves nothing here."""
    from memory_server_client import validate_task_processing
    payload = validate_task_processing(payload)
    if payload is None or not isinstance(session_id,str) or not session_id:
        return False
    processed=payload.get('processed')
    if isinstance(processed,list):
        for item in processed:
            if (isinstance(item,dict) and item.get('session_id')==session_id
                    and item.get('status')=='done'):
                state.update(tasks='done',task_counts=_counts(item.get('result')))
                return True
    if payload.get('status') in ('busy','remaining'):
        state['tasks']=payload['status']
    return False


def task_status_receipt(state, payload, session_id):
    if not isinstance(payload,dict):
        return False
    item=payload.get('session')
    if not isinstance(item,dict) or not {'session_id','status','processed_at','result'}<=item.keys():
        return False
    try:
        UUID(item.get('session_id'))
        UUID(session_id)
    except (ValueError,TypeError,AttributeError):
        return False
    # IDs are database text keys: legacy 32-hex and hyphenated forms may name
    # different rows despite representing the same UUID bits.
    if item['session_id']!=session_id:
        return False
    status=item.get('status')
    if status=='done':
        try:
            processed_at=datetime.fromisoformat(item.get('processed_at'))
        except (ValueError,TypeError):
            return False
        if processed_at.tzinfo is None or _counts(item.get('result')) is None:
            return False
        state.update(tasks='done',task_counts=_counts(item.get('result')))
        return True
    if status=='pending' and (item.get('processed_at') is not None or item.get('result') is not None):
        return False
    if status=='pending' and state['tasks'] not in ('busy','remaining'):
        state['tasks']='waiting'
    return False


def memory_receipt(state, payload, session_id):
    if not isinstance(payload,dict):
        return
    count=payload.get('pending_count')
    if type(count) is int and count>=0:
        state['pending_count']=count
    status=payload.get('status')
    if status in ('waiting','busy'):
        state['memory']=status
    elif status=='saved':
        ids=payload.get('processed_session_ids')
        if isinstance(ids,list) and all(isinstance(value,str) for value in ids):
            state['memory']='saved' if session_id in ids else 'waiting'
