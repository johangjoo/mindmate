"""Account-scoped wake phrase cache. No audio, persona, or memory is required."""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from src.wakeword.phrases import _name, compact_phrase

log = logging.getLogger(__name__)


class WakeProfile(BaseModel):
    user_id: str
    robot_name: str | None
    aliases: list[str]
    status: Literal["ready", "pending", "unavailable", "unsupported"]


def _current(conn, user_id):
    row = conn.execute("SELECT robot_name FROM users WHERE user_id=%s", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "User not found")
    raw = row["robot_name"]
    return raw, compact_phrase(_name(raw) or "")


class WakeProfiles:
    def __init__(self, get_conn, generate):
        self.get_conn = get_conn
        self.generate = generate

    def _claim(self, user_id):
        # Multiple devices, a preset change and a retried request can all race.
        # Only one worker reserves this name. A crash expires the reservation.
        with self.get_conn() as conn:
            _, name = _current(conn, user_id)
            if not name:
                return None
            row = conn.execute("""
                INSERT INTO robot_wake_phrases AS cache(user_id, name_key, retry_after)
                VALUES (%s, %s, now() + interval '1 minute')
                ON CONFLICT (user_id, name_key) DO UPDATE
                    SET retry_after=EXCLUDED.retry_after, failed=false
                    WHERE cache.aliases IS NULL AND cache.retry_after <= now()
                RETURNING retry_after
            """, (user_id, name)).fetchone()
            return (name, row["retry_after"]) if row else None

    def _finish(self, user_id, name, lease, aliases):
        # Never attach an old result to a new name or overwrite a newer worker.
        with self.get_conn() as conn:
            conn.execute("""
                UPDATE robot_wake_phrases SET aliases=%s, failed=%s,
                    retry_after=CASE WHEN %s THEN now() + interval '5 minutes' END
                WHERE user_id=%s AND name_key=%s AND retry_after=%s
            """, (aliases, aliases is None, aliases is None, user_id, name, lease))

    async def warm(self, user_id):
        """Run after responding. No DB connection is held during generation."""
        try:
            claim = await run_in_threadpool(self._claim, user_id)
            if claim is None:
                return
            name, lease = claim
            try:
                aliases = await self.generate(name)
            except Exception:
                log.warning("Wake alias generation unavailable; retry delayed")
                aliases = None
            await run_in_threadpool(self._finish, user_id, name, lease, aliases)
        except Exception:
            # A committed profile edit must stay successful even if the cache is down.
            log.warning("Wake alias cache unavailable")

    def sync(self, user_id: str, response: Response, background: BackgroundTasks) -> WakeProfile:
        response.headers["Cache-Control"] = "private, no-store"
        with self.get_conn() as conn:
            raw, name = _current(conn, user_id)
            result = WakeProfile(user_id=user_id, robot_name=raw, aliases=[], status="unsupported")
            if not name:
                return result
            row = conn.execute("""
                SELECT aliases, failed, retry_after <= now() AS due
                FROM robot_wake_phrases WHERE user_id=%s AND name_key=%s
            """, (user_id, name)).fetchone()
        if row and row["aliases"] is not None:
            result.aliases = row["aliases"]
            result.status = "ready"
        elif not row or row["due"]:
            # Also covers profiles saved before this feature was installed.
            background.add_task(self.warm, user_id)
            result.status = "pending"
        else:
            result.status = "unavailable" if row["failed"] else "pending"
        return result

    def router(self, authenticate):
        router = APIRouter(prefix="/users/{user_id}/wake-phrases", tags=["users"],
                           dependencies=[Depends(authenticate)])
        router.add_api_route("/sync", self.sync, methods=["POST"], response_model=WakeProfile)
        return router
