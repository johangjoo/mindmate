"""Prepare and rearm reminders for the account assigned to the exhibition."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from proactive.policy import allowed, candidate, task_version


REHEARSAL_DELIVERED = "exhibition_rehearsal_delivered"


def exhibition_enabled(user_id: str) -> bool:
    designated = os.environ.get("MINDMATE_EXHIBITION_USER_ID", "").strip()
    return bool(designated and user_id == designated)


class RearmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["prepare", "reset"]
    confirm: StrictBool
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    title: str | None = Field(default=None, min_length=1, max_length=150)


def _state(conn, user_id, now):
    settings_row = conn.execute("SELECT body FROM proactive_settings WHERE user_id=%s", (user_id,)).fetchone()
    settings = settings_row["body"] if settings_row else {"enabled": False, "timezone": "Asia/Seoul", "windows": []}
    zone = settings["timezone"]
    today = now.astimezone(ZoneInfo(zone)).date()
    rows = conn.execute("""SELECT t.* FROM future_tasks t WHERE t.user_id=%s AND (
        t.source_session_id IS NULL OR EXISTS (
            SELECT 1 FROM reminder_deliveries d WHERE d.user_id=t.user_id AND d.task_id=t.task_id
        )) ORDER BY t.task_id""", (user_id,)).fetchall()
    deliveries = conn.execute("""SELECT delivery_id,task_id,task_version,status,occurred_at
        FROM reminder_deliveries WHERE user_id=%s AND task_id IS NOT NULL ORDER BY delivery_id""",
        (user_id,)).fetchall()
    template = next((t for t in rows if t["source_session_id"] is None), None)
    # Playback removes the task. Its server-marked receipt retains the alarm
    # title for the operator's next explicit reset; manual deletions stay gone.
    archived = None if template else conn.execute("""SELECT delivery_id,title FROM reminder_deliveries
        WHERE user_id=%s AND task_id IS NULL AND task_deleted_at IS NOT NULL AND status='completed'
          AND reason=%s ORDER BY task_deleted_at DESC,delivery_id DESC LIMIT 1""",
        (user_id,REHEARSAL_DELIVERED)).fetchone()
    # Existing dated alarms keep their original times. An elapsed alarm needs a
    # new date in the task editor. The dedicated rehearsal can roll forward daily.
    versions = {t["task_id"]: task_version(t) for t in rows}
    eligible = {t["task_id"] for t in rows if candidate(t, now)}
    if template:
        eligible.add(template["task_id"])
    consumed = [d for d in deliveries if d["task_id"] in eligible and (
        d["task_version"] == versions[d["task_id"]] or (template and d["task_id"] == template["task_id"])
    )]
    consumed_tasks = sorted({d["task_id"] for d in consumed})
    attempted = {(d["task_id"], d["task_version"]) for d in deliveries}
    expired = sum(t["status"] == "pending" and t["task_id"] not in eligible and
                  (t["task_id"], versions[t["task_id"]]) in attempted for t in rows)
    busy = any(d["status"] in ("preparing", "playing") and d["occurred_at"] > now - timedelta(minutes=5)
               for d in consumed)
    needs_schedule = bool(template and (template["due_date"] != today or template["status"] != "pending"
                                     or template["due_time"] is not None or template["reminder_not_before"] is not None))
    # Compare the inventory shown at confirmation. A delayed request cannot
    # erase a visitor's newly consumed reminder after the previous reset.
    version_input = [str(today), sorted(versions.items()), [(d["delivery_id"],d["status"]) for d in consumed],
                     archived["delivery_id"] if archived else None]
    version = sha256(json.dumps(version_input).encode()).hexdigest()
    summary = dict(enabled=True, version=version, used_count=len(consumed_tasks)+int(bool(archived)),
                   outside_window_count=expired, busy=busy, needs_schedule=needs_schedule or bool(archived),
                   within_allowed_time=allowed(settings,now),
                   title=template["title"] if template else archived["title"] if archived else None)
    return summary, consumed, template, archived, today, zone


def create_router(get_conn, authenticate):
    router = APIRouter(prefix="/users/{user_id}", tags=["exhibition"], dependencies=[Depends(authenticate)])

    @router.get("/exhibition/reminders")
    def status(user_id: str):
        if not exhibition_enabled(user_id):
            return {"enabled": False}
        with get_conn() as conn:
            return _state(conn,user_id,datetime.now(timezone.utc))[0]

    @router.post("/exhibition/reminders")
    def rearm(user_id: str, value: RearmRequest):
        if not exhibition_enabled(user_id):
            raise HTTPException(403,"Not the exhibition account")
        if not value.confirm or (value.action == "prepare") != bool(value.title):
            raise HTTPException(422,"Explicit confirmation and valid action required")
        with get_conn() as conn:
            # Same first lock as claim, outcome, receipts and manual task edits.
            conn.execute("SELECT user_id FROM users WHERE user_id=%s FOR UPDATE",(user_id,))
            now = datetime.now(timezone.utc)
            state, consumed, template, archived, today, zone = _state(conn,user_id,now)
            if state["version"] != value.version:
                raise HTTPException(409,"Reminders changed; refresh")
            if state["busy"]:
                raise HTTPException(409,"A reminder is in progress")
            if value.action == "prepare" or archived:
                if value.action == "prepare" and (template or archived):
                    raise HTTPException(409,"Exhibition reminder already prepared")
                conn.execute("""INSERT INTO future_tasks
                    (user_id,source_key,title,due_date,timezone,time_precision,needs_clarification)
                    VALUES (%s,'exhibition:rehearsal',%s,%s,%s,'date',TRUE)""",
                    (user_id,archived["title"] if archived else value.title,today,zone))
                if archived:
                    conn.execute("DELETE FROM reminder_deliveries WHERE user_id=%s AND delivery_id=%s",
                                 (user_id,archived["delivery_id"]))
            if value.action == "reset":
                if not consumed and not state["needs_schedule"]:
                    return {"restored":0, "prepared":False}
                # Remove only the attempts in the confirmed inventory. Historical
                # records of intentionally removed/cancelled tasks stay intact.
                task_ids = {d["task_id"] for d in consumed}
                if consumed:
                    conn.execute("DELETE FROM reminder_deliveries WHERE user_id=%s AND delivery_id=ANY(%s)",
                                 (user_id,[d["delivery_id"] for d in consumed]))
                if template and (state["needs_schedule"] or template["task_id"] in task_ids):
                    task_ids.discard(template["task_id"])
                    conn.execute("""UPDATE future_tasks SET due_date=%s, due_time=NULL, scheduled_at=NULL,
                        timezone=%s, time_precision='date', needs_clarification=TRUE, status='pending',
                        reminder_not_before=NULL, delete_after_delivery=FALSE, revision=revision+1, updated_at=NOW()
                        WHERE user_id=%s AND task_id=%s""",(today,zone,user_id,template["task_id"]))
                if task_ids:
                    conn.execute("""UPDATE future_tasks SET revision=revision+1,updated_at=NOW()
                        WHERE user_id=%s AND task_id=ANY(%s)""",(user_id,list(task_ids)))
            marker = {"exhibition_reset_id": uuid4().hex}
            conn.execute("""INSERT INTO proactive_settings(user_id,body,version)
                VALUES(%s,%s,1) ON CONFLICT(user_id) DO UPDATE SET
                body=proactive_settings.body || %s, version=proactive_settings.version+1""",
                (user_id,Jsonb(dict(enabled=False,timezone=zone,windows=[],**marker)),Jsonb(marker)))
            return {"restored":state["used_count"] if value.action=="reset" else 0,
                    "prepared":value.action=="prepare"}

    return router
