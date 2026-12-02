"""Mint short-lived Realtime credentials for manually enrolled pilot users only."""
import os

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse


def reserve(conn, user_id):
    # The row lock/conditional update is shared by all server processes.
    today = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date"
    row = conn.execute(f"""
        UPDATE pilot_realtime_grants SET
            issued = CASE WHEN quota_day = {today} THEN issued + 1 ELSE 1 END,
            quota_day = {today}, last_issued = CURRENT_TIMESTAMP
        WHERE user_id = %s AND enabled
          AND (last_issued IS NULL OR last_issued <= CURRENT_TIMESTAMP - INTERVAL '10 seconds')
          AND (quota_day IS DISTINCT FROM {today} OR issued < 20)
        RETURNING user_id
    """, (user_id,)).fetchone()
    if row:
        return
    if not conn.execute("SELECT 1 FROM pilot_realtime_grants WHERE user_id=%s AND enabled",
                        (user_id,)).fetchone():
        raise HTTPException(403, "Realtime is not enabled for this account.")
    raise HTTPException(429, "Realtime start quota or cooldown reached.")


def create_router(get_conn, authenticate):
    router = APIRouter()

    @router.post("/users/{user_id}/realtime/client-secret", tags=["realtime"])
    def issue(user_id: str, _: None = Depends(authenticate)):
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if not key:
            raise HTTPException(503, "Realtime is not configured.")
        with get_conn() as conn:
            reserve(conn, user_id)
        try:
            result = httpx.post("https://api.openai.com/v1/realtime/client_secrets",
                headers={"Authorization": f"Bearer {key}"},
                json={"expires_after": {"anchor": "created_at", "seconds": 30},
                      "session": {"type": "realtime", "model":
                          os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime-2.1")}},
                timeout=12, follow_redirects=False)
            result.raise_for_status()
            payload = result.json()
            value, expires = payload["value"], payload["expires_at"]
            if not isinstance(value, str) or not value or not isinstance(expires, int):
                raise ValueError("Invalid credential response")
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise HTTPException(502, "Realtime provider unavailable.") from None
        return JSONResponse({"value": value, "expires_at": expires},
                            headers={"Cache-Control": "no-store, private"})
    return router
