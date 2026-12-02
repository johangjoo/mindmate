"""User-scoped conversation timing; independent of transcript saving/extraction."""
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator


class UsageUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    character_id: str = Field(min_length=1, max_length=80)
    started_at: AwareDatetime
    duration_seconds: float = Field(ge=0, le=2678400, allow_inf_nan=False)
    status: Literal['active', 'completed', 'interrupted']
    end_reason: Literal['sleep', 'exit', 'switch', 'error', 'cancelled', 'connection_lost'] | None = None

    @model_validator(mode='after')
    def valid(self):
        if (self.status == 'active') != (self.end_reason is None):
            raise ValueError('end reason required only for a finished conversation')
        if self.status == 'completed' and self.end_reason not in ('sleep', 'exit', 'switch'):
            raise ValueError('invalid normal completion reason')
        if self.status == 'interrupted' and self.end_reason not in ('error', 'cancelled', 'connection_lost'):
            raise ValueError('invalid interruption reason')
        if self.started_at + timedelta(seconds=self.duration_seconds) > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError('conversation timing is in the future')
        return self


def serialize(row, now=None):
    result = dict(row)
    now = now or datetime.now(timezone.utc)
    # Do not keep adding wall time after a device disappears. Report only confirmed time.
    confirmed_at = result['started_at'] + timedelta(seconds=result['duration_seconds'])
    if result['status'] == 'active' and (now - result['last_seen_at'] > timedelta(seconds=90) or
                                       now - confirmed_at > timedelta(seconds=90)):
        result.update(status='interrupted', end_reason='connection_lost',
                      ended_at=result['started_at'] + timedelta(seconds=result['duration_seconds']))
    result['confirmed_only'] = result['end_reason'] == 'connection_lost'
    return result


def create_router(get_conn, authenticate):
    router = APIRouter(prefix='/users/{user_id}/usage-sessions', tags=['usage'],
                       dependencies=[Depends(authenticate)])

    @router.put('/{usage_id}')
    def update(user_id: str, usage_id: UUID, payload: UsageUpdate):
        end = None if payload.status == 'active' else payload.started_at + timedelta(seconds=payload.duration_seconds)
        with get_conn() as conn:
            # One atomic upsert: late heartbeats cannot reopen a terminal record or reduce time.
            row = conn.execute('''INSERT INTO conversation_usage
                (user_id, usage_id, character_id, started_at, duration_seconds, ended_at, status, end_reason)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (user_id, usage_id) DO UPDATE SET
                    duration_seconds=EXCLUDED.duration_seconds, ended_at=EXCLUDED.ended_at,
                    status=EXCLUDED.status, end_reason=EXCLUDED.end_reason, last_seen_at=NOW()
                WHERE conversation_usage.status='active'
                    AND conversation_usage.duration_seconds <= EXCLUDED.duration_seconds
                    AND conversation_usage.started_at=EXCLUDED.started_at
                    AND conversation_usage.character_id=EXCLUDED.character_id
                RETURNING *''', (user_id, usage_id, payload.character_id, payload.started_at,
                                 payload.duration_seconds, end, payload.status, payload.end_reason)).fetchone()
            if row is None:
                row = conn.execute('SELECT * FROM conversation_usage WHERE user_id=%s AND usage_id=%s',
                                   (user_id, usage_id)).fetchone()
                if row['started_at'] != payload.started_at or row['character_id'] != payload.character_id:
                    raise HTTPException(409, 'Usage session identity mismatch')
            return serialize(row)

    @router.get('')
    def history(user_id: str, limit: int = Query(20, ge=1, le=100), before: UUID | None = None):
        with get_conn() as conn:
            boundary, params = '', [user_id]
            if before is not None:
                cursor = conn.execute('SELECT started_at, usage_id FROM conversation_usage WHERE user_id=%s AND usage_id=%s',
                                      (user_id, before)).fetchone()
                if cursor is None:
                    raise HTTPException(404, 'Usage cursor not found')
                boundary = ' AND (started_at, usage_id) < (%s,%s)'
                params.extend([cursor['started_at'], cursor['usage_id']])
            params.append(limit + 1)
            rows = conn.execute('SELECT * FROM conversation_usage WHERE user_id=%s' + boundary +
                                ' ORDER BY started_at DESC, usage_id DESC LIMIT %s', params).fetchall()
            return dict(items=[serialize(row) for row in rows[:limit]],
                        next_cursor=str(rows[limit - 1]['usage_id']) if len(rows) > limit else None)
    return router
