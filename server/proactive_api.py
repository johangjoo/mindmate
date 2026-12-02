"""Authenticated companion API. Prototype device registration uses the existing user key."""
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Literal, Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict, model_validator
from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation
from proactive.policy import allowed, candidate, aware, followup_version, task_version
from server import task_notices
from server.exhibition_api import REHEARSAL_DELIVERED

Frequency = Literal['high', 'medium', 'low']


class FrequencyUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    proactive_frequency: Frequency
    settings_version: int = Field(ge=0, strict=True)


class Window(BaseModel):
    model_config = ConfigDict(extra='forbid')
    day: int = Field(ge=0, le=6, strict=True)
    start: str = Field(pattern=r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$')
    end: str = Field(pattern=r'^(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)$')


class WeeklyDay(BaseModel):
    model_config = ConfigDict(extra='forbid')
    day: int = Field(ge=0, le=6, strict=True)  # Sunday=0, Monday=1 (existing API contract)
    enabled: bool = Field(strict=True)
    hours: list[Annotated[int, Field(ge=0, le=23, strict=True)]] = Field(max_length=24)

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.hours)) != len(self.hours):
            raise ValueError('duplicate hours')
        self.hours.sort()
        return self


def hourly_windows(week):
    """Retain disabled days' selections in the schedule, expose only effective windows."""
    result = []
    for day in week:
        if not day.enabled:
            continue
        hours = day.hours
        i = 0
        while i < len(hours):
            start = end = hours[i]
            i += 1
            while i < len(hours) and hours[i] == end + 1:
                end = hours[i]
                i += 1
            result.append(Window(day=day.day, start=f'{start:02d}:00', end=f'{end+1:02d}:00'))
    return result


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    proactive_frequency: Frequency = 'high'
    enabled: bool = Field(strict=True)
    timezone: str
    windows: list[Window] = Field(default_factory=list, max_length=168)
    weekly_schedule: list[WeeklyDay] | None = Field(default=None, min_length=7, max_length=7)
    pause_until: datetime | None = None
    settings_version: int = Field(ge=0, strict=True)

    @model_validator(mode='after')
    def valid(self):
        if self.weekly_schedule is not None:
            if {d.day for d in self.weekly_schedule} != set(range(7)):
                raise ValueError('each weekday must occur once')
            self.weekly_schedule.sort(key=lambda d: d.day)
            # The server derives effective windows; clients cannot enable an OFF day via windows.
            self.windows = hourly_windows(self.weekly_schedule)
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('invalid timezone')
        if self.pause_until is not None and self.pause_until.tzinfo is None:
            raise ValueError('offset required')
        minutes = set()
        for w in self.windows:
            a, b = [int(v[:2])*60+int(v[3:]) for v in (w.start, w.end)]
            if a == b:
                raise ValueError('empty/ambiguous window')
            for i in range(a, b if b > a else b + 1440):
                index = (w.day*1440+i) % 10080
                if index in minutes:
                    raise ValueError('overlapping windows')
                minutes.add(index)
        return self


class Heartbeat(BaseModel):
    device_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,80}$')
    name: str = Field(default='MindMate', min_length=1, max_length=80)
    applied_settings_version: int | None = Field(default=None, ge=0)


class Claim(BaseModel):
    device_id: str
    task_id: int
    version: str
    settings_version: int
    kind: Literal['reminder','followup'] = 'reminder'


class Outcome(BaseModel):
    device_id: str
    status: Literal['playing', 'completed', 'interrupted', 'failed', 'unknown', 'expired', 'deferred']
    reason: str | None = Field(default=None, max_length=100)


def retire_spoken_task(conn, uid, row):
    """Handle a new playback completion under the user and delivery locks."""
    if row['task_id'] is None:
        return
    task = conn.execute('SELECT * FROM future_tasks WHERE user_id=%s AND task_id=%s FOR UPDATE',
                        (uid,row['task_id'])).fetchone()
    if not task or task['status'] != 'pending':
        return
    version = followup_version(task) if row['notice_kind'] == 'followup' else task_version(task)
    if version != row['task_version']:
        return
    from server.task_processing import record_task_deleted
    record_task_deleted(conn, uid, task)
    conn.execute('DELETE FROM future_tasks WHERE user_id=%s AND task_id=%s', (uid,task['task_id']))
    # Keep the dedicated exhibition alarm recoverable by an explicit reset.
    rehearsal = task['source_session_id'] is None and task['source_key'] == 'exhibition:rehearsal'
    reason = REHEARSAL_DELIVERED if rehearsal else None
    conn.execute('UPDATE reminder_deliveries SET task_deleted_at=NOW(),reason=%s WHERE delivery_id=%s',
                 (reason,row['delivery_id']))


def create_router(get_conn, authenticate):
    router = APIRouter(prefix='/users/{user_id}', tags=['proactive'], dependencies=[Depends(authenticate)])

    def settings(conn, uid):
        row = conn.execute('SELECT body, version FROM proactive_settings WHERE user_id=%s', (uid,)).fetchone()
        body = dict(row['body']) if row else dict(enabled=False, timezone='Asia/Seoul', windows=[], pause_until=None)
        body.setdefault('proactive_frequency', 'high')
        device = conn.execute('SELECT applied_settings_version FROM proactive_devices WHERE user_id=%s', (uid,)).fetchone()
        return dict(body, settings_version=row['version'] if row else 0,
                    applied_settings_version=device['applied_settings_version'] if device else None)

    def device(conn, uid, now):
        row = conn.execute('SELECT * FROM proactive_devices WHERE user_id=%s', (uid,)).fetchone()
        if not row:
            return None
        return {**{k: row[k] for k in ('device_id','name','last_seen_at','applied_settings_version','revision')},
                'online': 0 <= (now-row['last_seen_at']).total_seconds() < 90}

    @router.get('/proactive-settings')
    def get_settings(user_id: str):
        with get_conn() as conn:
            return settings(conn, user_id)

    def current_settings(conn, user_id, expected_version):
        conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE', (user_id,))
        current = settings(conn, user_id)
        if current['settings_version'] != expected_version:
            raise HTTPException(409, 'settings version changed')
        return current

    def save_settings(conn, user_id, body, version):
        conn.execute('''INSERT INTO proactive_settings(user_id,body,version) VALUES(%s,%s,%s)
            ON CONFLICT(user_id) DO UPDATE SET body=EXCLUDED.body,version=EXCLUDED.version''',
            (user_id, Jsonb(body), version + 1))
        return settings(conn, user_id)

    @router.put('/proactive-settings')
    def put_settings(user_id: str, value: Settings):
        with get_conn() as conn:
            current = current_settings(conn, user_id, value.settings_version)
            body = value.model_dump(mode='json', exclude={'settings_version'})
            # Older schedule editors do not know about the frequency control.
            if 'proactive_frequency' not in value.model_fields_set:
                body['proactive_frequency'] = current['proactive_frequency']
            if current.get('exhibition_reset_id'):
                body['exhibition_reset_id'] = current['exhibition_reset_id']
            return save_settings(conn, user_id, body, value.settings_version)

    @router.patch('/proactive-settings/frequency')
    def set_frequency(user_id: str, value: FrequencyUpdate):
        with get_conn() as conn:
            current = current_settings(conn, user_id, value.settings_version)
            if current['proactive_frequency'] == value.proactive_frequency:
                return current
            body = {k: v for k, v in current.items()
                    if k not in {'settings_version', 'applied_settings_version'}}
            body['proactive_frequency'] = value.proactive_frequency
            return save_settings(conn, user_id, body, value.settings_version)

    @router.get('/device')
    def get_device(user_id: str):
        with get_conn() as conn:
            return device(conn,user_id,datetime.now(timezone.utc))

    @router.post('/device/heartbeat')
    def heartbeat(user_id: str, value: Heartbeat):
        with get_conn() as conn:
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE', (user_id,))
            old = device(conn,user_id,datetime.now(timezone.utc))
            if old and old['device_id'] != value.device_id:
                raise HTTPException(409,'another device is registered')
            if value.applied_settings_version is not None and value.applied_settings_version > settings(conn,user_id)['settings_version']:
                raise HTTPException(422,'unknown settings version')
            try:
                conn.execute('''INSERT INTO proactive_devices(user_id,device_id,name,last_seen_at,applied_settings_version)
                    VALUES(%s,%s,%s,NOW(),%s) ON CONFLICT(user_id) DO UPDATE SET
                    last_seen_at=NOW(), name=EXCLUDED.name, applied_settings_version=EXCLUDED.applied_settings_version''',
                    (user_id,value.device_id,value.name,value.applied_settings_version))
            except UniqueViolation:
                raise HTTPException(409,'device already registered')
            return device(conn,user_id,datetime.now(timezone.utc))

    @router.get('/proactive-snapshot')
    def snapshot(user_id: str, include_followups: bool = False):
        now = datetime.now(timezone.utc)
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM future_tasks WHERE user_id=%s AND status='pending' AND due_date IS NOT NULL", (user_id,)).fetchall()
            seen = {(r['task_id'], r['task_version']) for r in conn.execute(
                'SELECT task_id,task_version FROM reminder_deliveries WHERE user_id=%s',(user_id,)).fetchall()}
            items = [dict(c, attempted=(c['task_id'],c['version']) in seen)
                     for row in rows if (c := candidate(row,now))]
            if include_followups:
                items += [dict(c,attempted=(c['task_id'],c['version']) in seen)
                          for c in task_notices.followup_candidates(conn,user_id,rows,now)]
                items.sort(key=lambda c:(c['attempted'],c['kind']=='followup',aware(c['expires_at']),c['task_id']))
            else:
                items.sort(key=lambda c: (aware(c['expires_at']),c['task_id']))
            return dict(server_time=now, settings=settings(conn,user_id), candidates=items[:100])

    def followup_ready(conn, user_id, row, now):
        choices=task_notices.followup_candidates(conn,user_id,[row],now) if row else []
        if not choices:return None
        # A newly eligible normal reminder wins even if it appeared after snapshot.
        seen={(r['task_id'],r['task_version']) for r in conn.execute(
            'SELECT task_id,task_version FROM reminder_deliveries WHERE user_id=%s',(user_id,)).fetchall()}
        rows=conn.execute("SELECT * FROM future_tasks WHERE user_id=%s AND status='pending' AND due_date IS NOT NULL",
                          (user_id,)).fetchall()
        if any((c['task_id'],c['version']) not in seen for task in rows if (c:=candidate(task,now))):
            return None
        return choices[0]

    @router.post('/reminder-claims')
    def claim(user_id: str, value: Claim):
        with get_conn() as conn:
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,))
            now = datetime.now(timezone.utc)
            d = device(conn,user_id,now)
            s = settings(conn,user_id)
            if not d or d['device_id'] != value.device_id or not d['online']:
                raise HTTPException(409,'device unavailable')
            if s['settings_version'] != value.settings_version or not allowed(s,now):
                raise HTTPException(409,'notification not allowed')
            row = conn.execute('SELECT * FROM future_tasks WHERE user_id=%s AND task_id=%s FOR UPDATE',
                               (user_id,value.task_id)).fetchone()
            c = (followup_ready(conn,user_id,row,now) if value.kind=='followup'
                 else candidate(row,now) if row else None)
            if not c or c['version'] != value.version:
                raise HTTPException(409,'task changed or expired')
            delivery_id = uuid4().hex
            saved = conn.execute('''INSERT INTO reminder_deliveries(delivery_id,user_id,task_id,original_task_id,task_version,device_id,title,status,notice_kind)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'preparing',%s) ON CONFLICT(user_id,task_id,task_version) DO NOTHING RETURNING delivery_id''',
                (delivery_id,user_id,value.task_id,value.task_id,value.version,value.device_id,c['title'],value.kind)).fetchone()
            if not saved:
                raise HTTPException(409,'already attempted')
            return dict(delivery_id=delivery_id)

    @router.post('/reminder-deliveries/{delivery_id}')
    def outcome(user_id: str, delivery_id: str, value: Outcome):
        with get_conn() as conn:
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,))
            row = conn.execute('SELECT * FROM reminder_deliveries WHERE user_id=%s AND delivery_id=%s FOR UPDATE',
                               (user_id,delivery_id)).fetchone()
            if not row or row['device_id'] != value.device_id:
                raise HTTPException(404,'delivery missing')
            transitions = {'preparing': {'playing','interrupted','failed','unknown','expired','deferred'},
                           'playing': {'completed','interrupted','failed','unknown'}}
            if value.status != row['status'] and value.status not in transitions.get(row['status'],set()):
                raise HTTPException(409,'invalid outcome transition')
            # Replayed/legacy terminal receipts cannot delete a task retroactively.
            if row['status'] == value.status and value.status != 'playing':
                return dict(delivery_id=delivery_id,status=value.status)
            if value.status == 'playing':
                task = conn.execute('SELECT * FROM future_tasks WHERE user_id=%s AND task_id=%s',
                                    (user_id,row['task_id'])).fetchone()
                now=datetime.now(timezone.utc)
                c=(followup_ready(conn,user_id,task,now) if row.get('notice_kind','reminder')=='followup'
                   else candidate(task,now) if task else None)
                if (not c or c['version']!=row['task_version'] or
                        (row.get('notice_kind','reminder')=='followup' and not allowed(settings(conn,user_id),now))):
                    raise HTTPException(409,'task changed or removed')
            reason = None if value.status == 'completed' else value.reason
            conn.execute('UPDATE reminder_deliveries SET status=%s,reason=%s,occurred_at=NOW() WHERE delivery_id=%s',
                         (value.status,reason,delivery_id))
            if value.status == 'completed':
                retire_spoken_task(conn,user_id,row)
            return dict(delivery_id=delivery_id,status=value.status)

    @router.post('/reminder-deliveries/{delivery_id}/received')
    def received(user_id: str, delivery_id: str):
        with get_conn() as conn:
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,))
            row = conn.execute('SELECT * FROM reminder_deliveries WHERE user_id=%s AND delivery_id=%s FOR UPDATE',
                               (user_id,delivery_id)).fetchone()
            if not row:
                raise HTTPException(404,'delivery missing')
            if row['status'] not in ('playing','completed'):
                raise HTTPException(409,'delivery not presented')
            conn.execute('''UPDATE reminder_deliveries SET mobile_received_at=COALESCE(mobile_received_at,NOW())
                WHERE delivery_id=%s''',(delivery_id,))
            return dict(delivery_id=delivery_id,received=True)

    @router.get('/reminder-deliveries')
    def deliveries(user_id: str):
        with get_conn() as conn:
            return conn.execute('''SELECT delivery_id,task_id,original_task_id,title,status,occurred_at,reason,mobile_received_at,task_deleted_at,notice_kind
                FROM reminder_deliveries WHERE user_id=%s ORDER BY occurred_at DESC LIMIT 100''',(user_id,)).fetchall()

    @router.get('/task-notices')
    def notices(user_id: str):
        with get_conn() as conn:
            return task_notices.list_notices(conn,user_id,now=datetime.now(timezone.utc))

    def acknowledge_notice(user_id, notice_id, dismiss=False):
        with get_conn() as conn:
            try:
                return task_notices.acknowledge(conn,user_id,notice_id,dismiss=dismiss,now=datetime.now(timezone.utc))
            except KeyError:
                raise HTTPException(404,'notice missing')
            except ValueError:
                raise HTTPException(409,'notice changed or expired')

    @router.post('/task-notices/{notice_id}/seen')
    def notice_seen(user_id: str, notice_id: str):
        return acknowledge_notice(user_id,notice_id)

    @router.post('/task-notices/{notice_id}/dismiss')
    def notice_dismiss(user_id: str, notice_id: str):
        return acknowledge_notice(user_id,notice_id,dismiss=True)

    return router
