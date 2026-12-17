"""Single-use Live transport through the authenticated MindMate relay.

The relay owns OpenAI credentials and tool definitions. This module never retries a
session. STOP closes it; local audio suppression belongs to the session controller.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4

from websockets.asyncio.client import connect as WebSocketConnect

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]
MAX_FRAME_BYTES = 1_048_576
MAX_AUDIO_BYTES = 65_536
MAX_QUEUED_EVENTS = 64
OPEN_TIMEOUT = 15.0
START_TIMEOUT = 15.0
SEND_TIMEOUT = 5.0
CLOSE_TIMEOUT = 15.0
TRANSPORT_CLOSE_TIMEOUT = 3.0
LIVE_BUILTIN_VOICES = (
    "alloy", "ash", "ballad", "beacon", "bossa", "brise", "calandria", "cedar",
    "cinder", "compas", "coral", "delta", "destello", "echo", "flitz", "gleam",
    "halo", "harema", "hornero", "juni", "luciernaga", "marin", "meridian", "nira",
    "noeul", "nuri", "pearl", "quartz", "ripple", "sage", "shida", "shimmer",
    "sillage", "stone", "tempo", "verse", "vesper", "willow",
)


def validate_prompt_voice_id(value: Any) -> str:
    # The relay owns authorization and resolves the account-owned prompt record.
    if type(value) is not str or re.fullmatch(r"voice_[A-Za-z0-9_-]{1,240}", value) is None:
        raise ValueError("invalid_prompt_voice_id")
    return value


def _voice(value: Any) -> str | dict[str, str]:
    if type(value) is str and value in LIVE_BUILTIN_VOICES:
        return value
    if type(value) is dict and set(value) == {"id"}:
        try:
            return {"id": validate_prompt_voice_id(value["id"])}
        except ValueError:
            pass
    raise LiveClientError("invalid_options")


class LiveClientError(RuntimeError):
    """A fixed local error code; never contains remote data or credentials."""


@dataclass(slots=True, frozen=True)
class LiveClientOptions:
    base_url: str = field(repr=False)
    user_id: str = field(repr=False)
    api_key: str = field(repr=False)
    instructions: str = field(repr=False)
    backend_instructions: str = field(repr=False)
    voice: str | dict[str, str] = "noeul"
    reasoning_effort: str = "medium"


def relay_url(base_url: str, user_id: str) -> str:
    """Accept TLS, or plaintext loopback for local tests, without URL credentials."""
    try:
        if (not isinstance(base_url, str) or not base_url
                or any(ord(c) <= 32 or ord(c) == 127 for c in base_url)
                or "?" in base_url or "#" in base_url or "\\" in base_url):
            raise ValueError
        parsed = urlsplit(base_url)
        if (parsed.scheme not in {"https", "wss", "http", "ws"}
                or not parsed.hostname or parsed.username is not None
                or parsed.password is not None):
            raise ValueError
        # Reading port validates its syntax and range.
        _ = parsed.port
        if parsed.scheme in {"http", "ws"}:
            try:
                loopback = ipaddress.ip_address(parsed.hostname).is_loopback
            except ValueError:
                loopback = parsed.hostname.lower() == "localhost"
            if not loopback:
                raise ValueError
        if (not isinstance(user_id, str) or not user_id or len(user_id) > 256
                or any(ord(c) < 32 or ord(c) == 127 for c in user_id)
                or user_id in {".", ".."}):
            raise ValueError
        scheme = "wss" if parsed.scheme in {"https", "wss"} else "ws"
        path = parsed.path.rstrip("/") + "/users/" + quote(user_id, safe="") + "/live/session"
        return urlunsplit((scheme, parsed.netloc, path, "", ""))
    except (ValueError, TypeError, UnicodeError):
        raise LiveClientError("invalid_relay_url") from None


class NoRedirectConnect(WebSocketConnect):
    def process_redirect(self, exc: Exception) -> Exception:
        # Even a same-origin redirect must not forward X-API-Key.
        return LiveClientError("redirect_rejected")


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError


def _finite(value: Any, depth: int = 0) -> None:
    if depth > 40:
        raise ValueError
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) is list:
        for item in value:
            _finite(item, depth + 1)
        return
    if type(value) is dict and all(type(k) is str for k in value):
        for item in value.values():
            _finite(item, depth + 1)
        return
    raise ValueError


def _decode(raw: Any) -> dict[str, Any]:
    try:
        if type(raw) is not str or len(raw.encode("utf-8")) > MAX_FRAME_BYTES:
            raise ValueError
        value = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        _finite(value)
        if type(value) is not dict or type(value.get("type")) is not str or not value["type"]:
            raise ValueError
        return value
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError):
        raise LiveClientError("invalid_server_event") from None


def _encode(event: dict[str, Any]) -> str:
    try:
        _finite(event)
        encoded = json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_FRAME_BYTES:
            raise ValueError
        return encoded
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError):
        raise LiveClientError("invalid_client_event") from None


def _validate_command(event: Any) -> None:
    """Only the commands used by this adapter; the relay also validates them."""
    try:
        if type(event) is not dict:
            raise ValueError
        kind = event.get("type")
        if "event_id" in event and (type(event["event_id"]) is not str or not event["event_id"]):
            raise ValueError
        base = {"type", "event_id"}
        if kind == "response.create":
            if set(event) - base:
                raise ValueError
        elif kind == "response.item.create":
            if set(event) - (base | {"item"}):
                raise ValueError
            item = event.get("item")
            if (type(item) is not dict or set(item) != {"type", "call_id", "output"}
                    or item["type"] != "function_call_output"
                    or type(item["call_id"]) is not str or not item["call_id"]
                    or type(item["output"]) is not str):
                raise ValueError
            output = json.loads(item["output"], object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
            _finite(output)
        elif kind == "session.update":
            session = event.get("session")
            if (set(event) - (base | {"session"}) or type(session) is not dict
                    or set(session) != {"delegation"}):
                raise ValueError
            delegation = session["delegation"]
            if type(delegation) is not dict or set(delegation) != {"responses"}:
                raise ValueError
            responses = delegation["responses"]
            if (type(responses) is not dict or set(responses) != {"instructions"}
                    or type(responses["instructions"]) is not str):
                raise ValueError
        else:
            raise ValueError
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise LiveClientError("invalid_client_event") from None


class LiveClient:
    def __init__(self, options: LiveClientOptions) -> None:
        self._url = relay_url(options.base_url, options.user_id)
        if (not isinstance(options.api_key, str) or not options.api_key
                or any(ord(c) < 33 or ord(c) > 126 for c in options.api_key)
                or options.reasoning_effort not in ("low", "medium")
                or type(options.instructions) is not str
                or type(options.backend_instructions) is not str):
            raise LiveClientError("invalid_options")
        self._voice = _voice(options.voice)
        self._options = options
        self._socket: Any = None
        self._used = False
        self._started = False
        self._closing = False
        self._consuming = False
        self._opening_task: asyncio.Task | None = None
        self._reader_task: asyncio.Task | None = None
        self._close_task: asyncio.Task | None = None
        self._started_future: asyncio.Future | None = None
        self._connect_finished = asyncio.Event()
        self._connect_finished.set()
        self._reader_done = asyncio.Event()
        self._events_ready = asyncio.Event()
        self._events: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUED_EVENTS)
        self._send_lock = asyncio.Lock()
        self._transport_lock = asyncio.Lock()
        self.session_id: str | None = None
        self.close_confirmed = False
        self.error_code: str | None = None
        # websockets debug logs otherwise include authenticated handshake headers.
        self._logger = logging.Logger("mindmate.live.transport")
        self._logger.disabled = True

    async def connect(self) -> None:
        if self._used or self._closing:
            raise LiveClientError("client_already_used")
        self._used = True
        self._connect_finished.clear()
        self._started_future = asyncio.get_running_loop().create_future()
        try:
            connector = NoRedirectConnect(
                self._url, additional_headers={"X-API-Key": self._options.api_key},
                proxy=None, open_timeout=OPEN_TIMEOUT, close_timeout=TRANSPORT_CLOSE_TIMEOUT,
                max_size=MAX_FRAME_BYTES, max_queue=8, compression=None, logger=self._logger,
            )
            self._opening_task = asyncio.ensure_future(connector)
            self._socket = await self._opening_task
            if self._closing:
                raise LiveClientError("closing")
            await self._wire_send({
                "type": "session.start", "event_id": str(uuid4()),
                "session": {
                    "model": "gpt-live-1.1", "instructions": self._options.instructions, "store": False,
                    "audio": {"format": {"type": "audio/pcm", "rate": 24000},
                              "output": {"voice": self._voice}},
                    "delegation": {"type": "responses", "responses": {
                        "model": "gpt-6-luna", "reasoning": {"effort": self._options.reasoning_effort},
                        "instructions": self._options.backend_instructions,
                    }},
                },
            })
            self._reader_task = asyncio.create_task(self._read_events())
            await asyncio.wait_for(asyncio.shield(self._started_future), START_TIMEOUT)
            if self._closing or self._reader_done.is_set():
                raise LiveClientError(self.error_code or "session_ended")
        except asyncio.CancelledError:
            await self._shutdown_transport()
            if self._closing:
                raise LiveClientError("closing") from None
            raise
        except Exception as exc:
            self.error_code = str(exc) if isinstance(exc, LiveClientError) else (
                "start_timeout" if isinstance(exc, TimeoutError) else "connection_failed")
            await self._shutdown_transport()
            raise LiveClientError(self.error_code) from None
        finally:
            if self._started_future is not None:
                if not self._started_future.done():
                    self._started_future.cancel()
                elif not self._started_future.cancelled():
                    self._started_future.exception()  # Retrieve an error even after caller cancellation.
            self._connect_finished.set()

    async def _wire_send(self, event: dict[str, Any], *, application: bool = False) -> None:
        encoded = _encode(event)
        try:
            async with asyncio.timeout(SEND_TIMEOUT):
                async with self._send_lock:
                    if application and (not self._started or self._closing or self._reader_done.is_set()):
                        raise LiveClientError("session_not_ready")
                    if self._socket is None:
                        raise LiveClientError("session_not_ready")
                    await self._socket.send(encoded)
        except (TimeoutError, OSError):
            raise LiveClientError("send_failed") from None
        except Exception as exc:
            if isinstance(exc, LiveClientError):
                raise
            raise LiveClientError("send_failed") from None

    async def send_event(self, event: dict[str, Any]) -> None:
        _validate_command(event)
        await self._wire_send(event, application=True)

    async def send_input_audio(self, pcm: bytes) -> None:
        if type(pcm) is not bytes or not pcm or len(pcm) % 2 or len(pcm) > MAX_AUDIO_BYTES:
            raise LiveClientError("invalid_audio")
        await self._wire_send({"type": "session.input_audio.append",
                               "audio": base64.b64encode(pcm).decode("ascii")}, application=True)

    async def _read_events(self) -> None:
        try:
            async for raw in self._socket:
                event = _decode(raw)
                kind = event["type"]
                if kind == "session.started":
                    session = event.get("session")
                    if (self._started or type(session) is not dict
                            or type(session.get("id")) is not str or not session["id"]):
                        raise LiveClientError("invalid_start_ack")
                    self.session_id = session["id"]
                    self._started = True
                    if self._started_future is not None and not self._started_future.done():
                        self._started_future.set_result(None)
                elif not self._started:
                    raise LiveClientError("start_rejected" if kind == "error" else "invalid_start_ack")
                self._events.put_nowait(event)
                self._events_ready.set()
                if kind == "session.closed":
                    self.close_confirmed = True
                    break
            if not self.close_confirmed:
                self.error_code = "connection_closed"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error_code = (str(exc) if isinstance(exc, LiveClientError)
                               else "event_queue_full" if isinstance(exc, asyncio.QueueFull)
                               else "receive_failed")
        finally:
            if self._started_future is not None and not self._started_future.done():
                self._started_future.set_exception(LiveClientError(self.error_code or "session_ended"))
            self._reader_done.set()
            self._events_ready.set()

    async def receive_events(self, handler: EventHandler) -> None:
        """Consume the ordered stream through close, including its last transcripts."""
        if self._consuming:
            raise LiveClientError("receiver_already_running")
        if not self._used:
            raise LiveClientError("session_not_ready")
        self._consuming = True
        try:
            while True:
                while not self._events.empty():
                    await handler(self._events.get_nowait())
                if self._reader_done.is_set():
                    break
                self._events_ready.clear()
                await self._events_ready.wait()
            if self.error_code:
                raise LiveClientError(self.error_code)
        finally:
            self._consuming = False

    async def interrupt(self) -> bool:
        """STOP terminates this session; it does not invent a response-cancel command."""
        return await self.close()

    async def close(self) -> bool:
        """Idempotent close, safe alongside receive_events; ACK wait is at most 15s."""
        self._closing = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close_impl())
        return await asyncio.shield(self._close_task)

    async def _close_impl(self) -> bool:
        try:
            if not self._connect_finished.is_set():
                if self._opening_task is not None and not self._opening_task.done():
                    self._opening_task.cancel()
                if self._started_future is not None and not self._started_future.done():
                    self._started_future.set_exception(LiveClientError("closing"))
                await asyncio.wait_for(self._connect_finished.wait(), TRANSPORT_CLOSE_TIMEOUT)
            if self._started and not self._reader_done.is_set():
                async with asyncio.timeout(CLOSE_TIMEOUT):
                    await self._wire_send({"type": "session.close", "event_id": str(uuid4())})
                    await self._reader_done.wait()
        except TimeoutError:
            self.error_code = "close_timeout"
        except Exception:
            self.error_code = self.error_code or "close_failed"
        finally:
            await self._shutdown_transport()
        return self.close_confirmed

    async def _shutdown_transport(self) -> None:
        async with self._transport_lock:
            if self._socket is not None:
                socket, self._socket = self._socket, None
                try:
                    await asyncio.wait_for(socket.close(), TRANSPORT_CLOSE_TIMEOUT)
                except Exception:
                    self.error_code = self.error_code or "transport_close_failed"
            if self._reader_task is not None and not self._reader_task.done():
                self._reader_task.cancel()
                await asyncio.gather(self._reader_task, return_exceptions=True)
            self._reader_done.set()
            self._events_ready.set()
