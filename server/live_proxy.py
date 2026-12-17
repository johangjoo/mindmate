"""Authenticated notebook Live transport; project credentials stay on this server.

Wire contract: https://developers.openai.com/api/docs/guides/voice-websockets
Delegation: https://developers.openai.com/api/docs/guides/live-delegation
The notebook executes the canonical local functions. This module only relays
their completed results; it never executes tools or stores conversation text.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
from copy import deepcopy
import json
import os
import re

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
import websockets

from server.pilot_realtime import reserve
from server.live_voices import LiveVoiceError
from src.tools import TOOL_DEFINITIONS


LIVE_URL = "wss://api.openai.com/v1/live/sessions"
LIVE_MODEL = "gpt-live-1.1"
BACKEND_MODEL = "gpt-6-luna"
# Official Live voice catalog (2026-12-02). Realtime has a separate 10-voice list.
LIVE_VOICES = frozenset({
    "alloy", "ash", "ballad", "beacon", "bossa", "brise", "calandria", "cedar",
    "cinder", "compas", "coral", "delta", "destello", "echo", "flitz", "gleam",
    "halo", "harema", "hornero", "juni", "luciernaga", "marin", "meridian",
    "nira", "noeul", "nuri", "pearl", "quartz", "ripple", "sage", "shida",
    "shimmer", "sillage", "stone", "tempo", "verse", "vesper", "willow",
})
_VOICE_ID = re.compile(r"voice_[A-Za-z0-9_-]{1,240}\Z")
START_TIMEOUT = 20.0
CONNECT_TIMEOUT = 15.0
CLOSE_TIMEOUT = 15.0
SEND_TIMEOUT = 15.0
MAX_EVENT_BYTES = 1024 * 1024
MAX_TOOL_OUTPUT_BYTES = 128 * 1024
MAX_INSTRUCTION_CHARS = 65536
# A byte bound prevents oversized frames; the provider enforces the 500-token
# append limit with its own tokenizer. Clients must split longer context.
MAX_APPEND_BYTES = 8192
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,512}\Z")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}\Z")
_SERVER_EVENTS = frozenset({
    "session.started", "session.updated", "session.closed", "session.usage.updated",
    "session.input_transcript.delta", "session.output_transcript.delta",
    "session.output_audio.delta", "session.delegation.created",
    "session.instructions.appended", "session.thinking.appended",
    "session.commentary.appended", "session.input_audio.muted",
    "session.input_audio.unmuted", "response.event", "error",
})


class InvalidEvent(ValueError):
    """Client protocol error; never include supplied values in error messages."""


class ProviderFailure(RuntimeError):
    pass


class _NoRedirectConnect(websockets.connect):
    def process_redirect(self, exc):
        # websockets otherwise forwards additional_headers across redirects.
        return exc


async def _connect(key):
    return await _NoRedirectConnect(
        LIVE_URL, additional_headers={"Authorization": f"Bearer {key}"},
        proxy=None, compression=None, open_timeout=CONNECT_TIMEOUT,
        close_timeout=3, max_size=MAX_EVENT_BYTES,
    )


def _object(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise InvalidEvent("Unsupported event fields.")
    return value


def _string(value, limit, *, empty=True):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value):
        raise InvalidEvent("Invalid text field.")
    return value


def _event_id(event):
    value = event.get("event_id")
    if value is not None and (not isinstance(value, str) or not _ID.fullmatch(value)):
        raise InvalidEvent("Invalid event identifier.")
    return {"event_id": value} if value is not None else {}


def _history(items):
    if not isinstance(items, list) or len(items) > 128:
        raise InvalidEvent("Invalid startup history.")
    for item in items:
        _object(item, {"type", "role", "content"}, {"type", "role", "content"})
        role = item["role"]
        if item["type"] != "message" or role not in ("developer", "user", "assistant"):
            raise InvalidEvent("Only text messages are supported.")
        parts = item["content"]
        if not isinstance(parts, list) or len(parts) != 1:
            raise InvalidEvent("Each history message requires one text part.")
        part = _object(parts[0], {"type", "text"}, {"type", "text"})
        types = ("text", "output_text") if role == "assistant" else ("input_text",)
        if part["type"] not in types:
            raise InvalidEvent("Only text messages are supported.")
        _string(part["text"], MAX_INSTRUCTION_CHARS)
    return deepcopy(items)


def validate_start(event, *, resolve_voice=None):
    """Rebuild the startup configuration, never forwarding client tool schemas."""
    _object(event, {"type", "event_id", "session"}, {"type", "session"})
    if event["type"] != "session.start":
        raise InvalidEvent("The first event must be session.start.")
    session = _object(event["session"],
                      {"model", "instructions", "audio", "delegation", "input", "store"})
    if session.get("model", LIVE_MODEL) != LIVE_MODEL or session.get("store", False) is not False:
        raise InvalidEvent("Unsupported Live configuration.")
    audio = _object(session.get("audio", {}), {"format", "output"})
    if audio.get("format", {"type": "audio/pcm", "rate": 24000}) != {"type": "audio/pcm", "rate": 24000}:
        raise InvalidEvent("Live requires PCM16 mono at 24000 Hz.")
    output = _object(audio.get("output", {}), {"voice"})
    voice = output.get("voice", "noeul")
    instructions = _string(session.get("instructions", ""), MAX_INSTRUCTION_CHARS)
    if isinstance(voice, dict):
        _object(voice, {"id"}, {"id"})
        voice_id = voice["id"]
        if not isinstance(voice_id, str) or not _VOICE_ID.fullmatch(voice_id) or resolve_voice is None:
            raise InvalidEvent("Unsupported Live voice.")
        try:
            saved = resolve_voice(voice_id)
        except (HTTPException, LiveVoiceError, ValueError):
            raise InvalidEvent("Live voice is not available for this account.") from None
        if (not isinstance(saved, dict) or saved.get("voice_id") != voice_id
                or not isinstance(saved.get("prompt"), str) or not saved["prompt"]
                or len(saved["prompt"]) > 2000):
            raise InvalidEvent("Live voice is not available for this account.")
        # The provider recommends repeating the saved voice description in the
        # frontend instructions. Only the server-owned description is accepted.
        instructions = _string(
            instructions + "\n\nVoice description:\n" + saved["prompt"], MAX_INSTRUCTION_CHARS)
        voice = {"id": voice_id}
    elif not isinstance(voice, str) or voice not in LIVE_VOICES:
        raise InvalidEvent("Unsupported Live voice.")
    delegation = _object(session.get("delegation", {}), {"type", "responses"})
    if delegation.get("type", "responses") != "responses":
        raise InvalidEvent("Responses delegation is required.")
    backend = _object(delegation.get("responses", {}), {"model", "instructions", "reasoning"})
    if backend.get("model", BACKEND_MODEL) != BACKEND_MODEL:
        raise InvalidEvent("Unsupported backend model.")
    # Accept the previous client value, but keep the effective effort server-owned.
    reasoning = backend.get("reasoning", {"effort": "medium"})
    if reasoning not in ({"effort": "low"}, {"effort": "medium"}):
        raise InvalidEvent("Unsupported reasoning configuration.")
    tools = deepcopy(TOOL_DEFINITIONS)
    for tool in tools:
        tool["strict"] = False
    return {
        "type": "session.start", **_event_id(event), "session": {
            "model": LIVE_MODEL,
            "instructions": instructions,
            "input": _history(session.get("input", [])), "store": False,
            "audio": {"format": {"type": "audio/pcm", "rate": 24000}, "output": {"voice": voice}},
            "delegation": {"type": "responses", "responses": {
                "model": BACKEND_MODEL, "reasoning": {"effort": "medium"},
                "instructions": _string(backend.get("instructions", ""), MAX_INSTRUCTION_CHARS),
                "tools": tools, "tool_choice": "auto",
            }},
        },
    }


def validate_command(event, pending_calls):
    """Allow only the commands needed by the notebook adapter."""
    if not isinstance(event, dict):
        raise InvalidEvent("Expected an event object.")
    kind = event.get("type")
    if not isinstance(kind, str):
        raise InvalidEvent("Expected an event type.")
    common = {"type", "event_id"}
    result = {"type": kind, **_event_id(event)}
    if kind == "session.input_audio.append":
        _object(event, common | {"audio"}, {"audio"})
        data = _string(event["audio"], MAX_EVENT_BYTES, empty=False)
        try:
            pcm = base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error):
            raise InvalidEvent("Invalid PCM audio.") from None
        if not pcm or len(pcm) % 2:
            raise InvalidEvent("PCM audio requires complete 16-bit samples.")
        result["audio"] = data
    elif kind in {"session.input_audio.mute", "session.input_audio.unmute", "session.close", "response.create"}:
        _object(event, common)
    elif kind in {"session.instructions.append", "session.thinking.append", "session.commentary.append"}:
        _object(event, common | {"delegation_id", "content"}, {"delegation_id", "content"})
        if event["delegation_id"] is not None:
            raise InvalidEvent("This session only accepts session-wide context.")
        content = _string(event["content"], MAX_APPEND_BYTES, empty=False)
        if len(content.encode("utf-8")) > MAX_APPEND_BYTES:
            raise InvalidEvent("Context append is too large; split it into 500-token parts.")
        result.update(delegation_id=None, content=content)
    elif kind == "response.item.create":
        _object(event, common | {"item"}, {"item"})
        item = event["item"]
        if isinstance(item, dict) and item.get("type") == "message":
            if item.get("role") != "user":
                raise InvalidEvent("Only user text can be appended to the backend.")
            result["item"] = _history([item])[0]
        else:
            item = _object(item, {"type", "call_id", "output"}, {"type", "call_id", "output"})
            call_id = _string(item["call_id"], 512, empty=False)
            if item["type"] != "function_call_output" or call_id not in pending_calls:
                raise InvalidEvent("Unknown or already completed function call.")
            text = _string(item["output"], MAX_TOOL_OUTPUT_BYTES)
            if len(text.encode("utf-8")) > MAX_TOOL_OUTPUT_BYTES:
                raise InvalidEvent("Tool result exceeds 128 KiB.")
            result["item"] = dict(item)
    elif kind == "session.update":
        _object(event, common | {"session"}, {"session"})
        session = _object(event["session"], {"delegation"}, {"delegation"})
        delegation = _object(session["delegation"], {"type", "responses"}, {"responses"})
        if delegation.get("type", "responses") != "responses":
            raise InvalidEvent("Cannot change delegation mode.")
        backend = _object(delegation["responses"], {"instructions"}, {"instructions"})
        result["session"] = {"delegation": {"type": "responses", "responses": {
            "instructions": _string(backend["instructions"], MAX_INSTRUCTION_CHARS),
        }}}
    else:
        # Realtime response.cancel is not a Live command. Use a trusted
        # instructions.append plus local playback stop/queue clearing instead.
        raise InvalidEvent("Unsupported Live event.")
    return result


def _parse(raw):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_EVENT_BYTES:
        raise InvalidEvent("Expected a bounded JSON text frame.")
    try:
        value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, RecursionError):
        raise InvalidEvent("Invalid JSON event.") from None
    if not isinstance(value, dict):
        raise InvalidEvent("Expected an event object.")
    return value


async def _receive_client(socket):
    message = await socket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    return _parse(message.get("text"))


def _sanitize(value, secrets):
    """Keep usage/events intact, but never reflect provider diagnostics or keys."""
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, list):
        return [_sanitize(item, secrets) for item in value]
    if isinstance(value, dict):
        if value.get("type") == "error":
            detail = value.get("error", value)
            detail = detail if isinstance(detail, dict) else {}
            code = detail.get("code")
            error = {"code": code if isinstance(code, str) and _CODE.fullmatch(code) else "provider_error",
                     "message": "Live provider rejected the request."}
            event_id = detail.get("client_event_id")
            if isinstance(event_id, str) and _ID.fullmatch(event_id):
                error["client_event_id"] = event_id
            return {"type": "error", "error": _sanitize(error, secrets)}
        result = {}
        for key, item in value.items():
            if key in {"authorization", "api_key", "client_secret", "headers"}:
                continue
            if key == "error" and item is not None:
                item = item if isinstance(item, dict) else {}
                code = item.get("code")
                error = {"code": code if isinstance(code, str) and _CODE.fullmatch(code) else "provider_error",
                         "message": "Live provider rejected the request."}
                event_id = item.get("client_event_id")
                if isinstance(event_id, str) and _ID.fullmatch(event_id):
                    error["client_event_id"] = event_id
                result[key] = _sanitize(error, secrets)
            else:
                result[_sanitize(key, secrets)] = _sanitize(item, secrets)
        return result
    return value


async def _relay(client, upstream, secrets):
    started = False
    closing = False
    pending_calls = set()
    tool_names = {tool["name"] for tool in TOOL_DEFINITIONS}

    async def send_up(event):
        await asyncio.wait_for(upstream.send(json.dumps(event, ensure_ascii=False)), SEND_TIMEOUT)

    async def from_client():
        nonlocal closing
        while True:
            event = await _receive_client(client)
            if not started:
                raise InvalidEvent("Wait for session.started before sending commands.")
            event = validate_command(event, pending_calls)
            await send_up(event)
            if event["type"] == "response.item.create" and event["item"]["type"] == "function_call_output":
                pending_calls.remove(event["item"]["call_id"])
            if event["type"] == "session.close":
                closing = True
                return

    async def from_provider():
        nonlocal started, closing
        deadline = asyncio.get_running_loop().time() + START_TIMEOUT
        while True:
            if started:
                raw = await upstream.recv()
            else:
                remaining = max(0, deadline - asyncio.get_running_loop().time())
                raw = await asyncio.wait_for(upstream.recv(), remaining)
            try:
                event = _parse(raw)
            except InvalidEvent:
                raise ProviderFailure() from None
            kind = event.get("type")
            if kind not in _SERVER_EVENTS:
                continue
            if kind == "session.started":
                started = True
            if kind == "response.event":
                nested = event.get("event", {})
                if not isinstance(nested, dict):
                    raise ProviderFailure()
                if nested.get("type") == "response.output_item.done":
                    item = nested.get("item", {})
                    if not isinstance(item, dict):
                        raise ProviderFailure()
                    if item.get("type") == "function_call":
                        call_id = item.get("call_id")
                        if (item.get("name") not in tool_names or not isinstance(call_id, str)
                                or not _ID.fullmatch(call_id)):
                            raise ProviderFailure()
                        pending_calls.add(call_id)
            await asyncio.wait_for(client.send_json(_sanitize(event, secrets)), SEND_TIMEOUT)
            if kind == "session.closed":
                closing = True
                return
            if kind == "error" and not started:
                raise ProviderFailure()

    sender = asyncio.create_task(from_client())
    receiver = asyncio.create_task(from_provider())
    try:
        done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        # Inspect a completed provider task first (including its exception).
        if receiver in done:
            await receiver
        else:
            await sender
            # A graceful session.close must leave the read loop alive for usage.
            await asyncio.wait_for(receiver, CLOSE_TIMEOUT)
    finally:
        sender.cancel()
        receiver.cancel()
        await asyncio.gather(sender, receiver, return_exceptions=True)
        if started and not closing:
            try:
                await send_up({"type": "session.close"})
            except Exception:
                pass


async def _error(socket, code, message, close_code=1008):
    try:
        await asyncio.wait_for(socket.send_json({"type": "error", "error": {
            "code": code, "message": message,
        }}), SEND_TIMEOUT)
    except Exception:
        pass
    try:
        await socket.close(code=close_code)
    except Exception:
        pass


def _enroll_users():
    return {value.strip() for value in
            os.getenv("MINDMATE_LIVE_ENROLL_USERS", "").split(",") if value.strip()}


def authorize_voice_creation(get_conn, user_id):
    """Read-only eligibility check; creation doesn't consume a session start.

    Prompt voices use organization-scoped resources, so only Live-enabled users
    can create them. An explicitly disabled grant takes precedence over enrollment.
    """
    with get_conn() as conn:
        row = conn.execute(
            "SELECT enabled FROM pilot_realtime_grants WHERE user_id = %s", (user_id,)
        ).fetchone()
    if row is not None:
        enabled = row["enabled"] is True
    else:
        enabled = user_id in _enroll_users()
    if not enabled:
        raise HTTPException(403, "Live is not enabled for this account.")


def create_router(get_conn, authenticate, *, voice_service=None):
    router = APIRouter()

    def reserve_start(user_id):
        with get_conn() as conn:
            if user_id in _enroll_users():
                # This grants shared Realtime/Live access, not a second quota.
                # Existing disabled grants and counters must remain untouched.
                # Removing the env entry stops enrollment, not an existing grant.
                conn.execute("""
                    INSERT INTO pilot_realtime_grants (user_id) VALUES (%s)
                    ON CONFLICT (user_id) DO NOTHING
                """, (user_id,))
            reserve(conn, user_id)

    @router.websocket("/users/{user_id}/live/session")
    async def live_session(websocket: WebSocket, user_id: str):
        upstream = None
        accepted = False
        key = ""
        user_key = websocket.headers.get("x-api-key")
        try:
            # A FastAPI HTTP Security dependency isn't automatically applied to
            # this WebSocket. Pass its real header value explicitly off-loop.
            await asyncio.to_thread(authenticate, user_id, user_key)
            await websocket.accept()
            accepted = True
            event = await asyncio.wait_for(_receive_client(websocket), START_TIMEOUT)
            resolver = (lambda voice_id: voice_service.resolve_voice(user_id, voice_id)) if voice_service else None
            # Owned prompt-voice resolution reads local metadata off the socket
            # loop; invalid/missing/deleted voices never reserve a paid session.
            start = await asyncio.to_thread(validate_start, event, resolve_voice=resolver)
            key = os.getenv("OPENAI_API_KEY", "").strip()
            if not key:
                await _error(websocket, "live_not_configured", "Live is not configured.", 1011)
                return
            # Invalid starts never consume the shared pilot quota or dial OpenAI.
            await asyncio.to_thread(reserve_start, user_id)
            upstream = await asyncio.wait_for(_connect(key), CONNECT_TIMEOUT)
            await asyncio.wait_for(upstream.send(json.dumps(start, ensure_ascii=False)), SEND_TIMEOUT)
            await _relay(websocket, upstream, (key, user_key))
        except HTTPException as exc:
            if accepted:
                code = "live_quota_exceeded" if exc.status_code == 429 else "live_not_enabled"
                await _error(websocket, code, "Live start is not permitted for this account.")
            else:
                # Do not reveal whether a different user's account exists.
                await websocket.close(code=4401)
        except InvalidEvent as exc:
            await _error(websocket, "invalid_live_event", str(exc))
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            raise
        except Exception:
            if accepted:
                await _error(websocket, "live_provider_unavailable",
                             "Live connection ended without complete finalization.", 1011)
            else:
                await websocket.close(code=1011)
        finally:
            if upstream is not None:
                try:
                    await asyncio.wait_for(upstream.close(), 5)
                except Exception:
                    pass
            if accepted:
                try:
                    await websocket.close()
                except Exception:
                    pass

    return router
