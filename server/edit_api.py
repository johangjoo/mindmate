"""Authenticated memory corrections and task management."""
from datetime import date, datetime, time, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
import numpy as np

from server.future_tasks import FutureTaskResponse


class FactEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    content: str = Field(min_length=1, max_length=10000)
    expected_content: str = Field(max_length=10000)

    @field_validator('content')
    @classmethod
    def nonempty(cls, value):
        if not value.strip(): raise ValueError('empty content')
        return value.strip()


class TaskEdit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(min_length=1, max_length=500)
    due_date: date
    due_time: time | None = None
    time_precision: Literal['date', 'hour', 'minute'] = 'date'
    status: Literal['pending', 'completed', 'cancelled']
    revision: int = Field(ge=0, strict=True)

    @field_validator('title')
    @classmethod
    def nonempty(cls, value):
        if not value.strip(): raise ValueError('empty title')
        return value.strip()

    @field_validator('due_time')
    @classmethod
    def minute_clock(cls, value):
        if value is not None and (value.tzinfo is not None or value.second or value.microsecond):
            raise ValueError('local hour and minute required')
        return value


class TaskDelete(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=0, strict=True)


def edited_schedule(value, zone_name):
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, 'Invalid task timezone')
    scheduled = None
    precision = 'date'
    if value.due_time is not None:
        local = datetime.combine(value.due_date, value.due_time)
        first, second = local.replace(tzinfo=zone, fold=0), local.replace(tzinfo=zone, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise HTTPException(422, 'Ambiguous or nonexistent time')
        scheduled = first
        precision = 'hour' if value.time_precision == 'hour' and value.due_time.minute == 0 else 'minute'
    now = datetime.now(timezone.utc).astimezone(zone)
    if value.status == 'pending' and (value.due_date < now.date() or (scheduled and scheduled <= now)):
        raise HTTPException(422, 'Pending task must be in the future')
    return scheduled, precision


def embed_correction(text):
    from server import memory
    return memory.get_client().with_options(timeout=12, max_retries=0).embeddings.create(
        model=memory.MODEL_EMBEDDING, input=text).data[0].embedding


def create_router(get_conn, authenticate, serialize_fact, refresh_facts, embed=embed_correction):
    router = APIRouter(prefix='/users/{user_id}', tags=['editing'], dependencies=[Depends(authenticate)])

    @router.patch('/facts/{memory_id}')
    def edit_fact(user_id: str, memory_id: int, value: FactEdit):
        with get_conn() as conn:
            old = conn.execute('SELECT * FROM memory_facts WHERE user_id=%s AND memory_id=%s', (user_id,memory_id)).fetchone()
        if old is None: raise HTTPException(404, 'Fact not found')
        if old['content'] != value.expected_content: raise HTTPException(409, 'Fact changed; reload')
        if old['content'] == value.content:
            return dict(updated=serialize_fact(old), updated_memory_sections=[])
        # No row lock while the remote embedding request runs. CAS rechecks at write time.
        try:
            vector = np.asarray(embed(value.content), dtype=np.float32)
            if vector.shape != (1536,) or not np.isfinite(vector).all():
                raise ValueError('invalid embedding')
        except Exception:
            raise HTTPException(502, 'Memory update unavailable; no change saved') from None
        with get_conn() as conn:
            row = conn.execute('''UPDATE memory_facts SET content=%s, summary_for_prompt=%s, embedding=%s
                WHERE user_id=%s AND memory_id=%s AND content=%s RETURNING *''',
                (value.content,value.content,vector,user_id,memory_id,value.expected_content)).fetchone()
            if row is None: raise HTTPException(409, 'Fact changed or removed; reload')
            sections = refresh_facts(conn, user_id=user_id, results=[{'fact':row}])
        return dict(updated=serialize_fact(row), updated_memory_sections=sections)

    @router.patch('/future-tasks/{task_id}', response_model=FutureTaskResponse)
    def edit_task(user_id: str, task_id: int, value: TaskEdit):
        with get_conn() as conn:
            # Same lock order as reminder claims/receipts; edit cannot race a claim transaction.
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,))
            row = conn.execute('SELECT * FROM future_tasks WHERE user_id=%s AND task_id=%s FOR UPDATE',(user_id,task_id)).fetchone()
            if row is None: raise HTTPException(404, 'Task not found')
            if row['revision'] != value.revision: raise HTTPException(409, 'Task changed; reload')
            scheduled, precision = edited_schedule(value,row['timezone'])
            return conn.execute('''UPDATE future_tasks SET title=%s,due_date=%s,due_time=%s,
                scheduled_at=%s,time_precision=%s,needs_clarification=%s,status=%s,
                revision=revision+1,updated_at=NOW()
                WHERE user_id=%s AND task_id=%s RETURNING *''',
                (value.title,value.due_date,value.due_time,scheduled,precision,scheduled is None,
                 value.status,user_id,task_id)).fetchone()

    @router.delete('/future-tasks/{task_id}')
    def delete_task(user_id: str, task_id: int, value: TaskDelete):
        with get_conn() as conn:
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,))
            row = conn.execute('SELECT * FROM future_tasks WHERE user_id=%s AND task_id=%s FOR UPDATE',(user_id,task_id)).fetchone()
            if row is None: raise HTTPException(404, 'Task not found')
            if row['revision'] != value.revision: raise HTTPException(409, 'Task changed; reload')
            # Preserve past delivery titles/IDs; a deleted task must not remain playable.
            from server.task_processing import record_task_deleted
            record_task_deleted(conn, user_id, row)
            conn.execute('''UPDATE reminder_deliveries SET task_deleted_at=NOW(),
                status=CASE WHEN status='preparing' THEN 'deferred' ELSE status END,
                reason=CASE WHEN status='preparing' THEN 'task_deleted' ELSE reason END
                WHERE user_id=%s AND task_id=%s''',(user_id,task_id))
            conn.execute('DELETE FROM future_tasks WHERE user_id=%s AND task_id=%s',(user_id,task_id))
        return dict(deleted=True,task_id=task_id)

    return router
