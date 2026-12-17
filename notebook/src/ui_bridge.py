"""Loopback-only kiosk HTTP/WebSocket bridge; contains no user data or keys."""
from __future__ import annotations

import asyncio
import json
import mimetypes
from pathlib import Path
from urllib.parse import unquote, urlsplit

from websockets.asyncio.server import Server, ServerConnection, broadcast, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response


UI_PORT = 8766  # CosyVoice uses 8765.
CHARACTERS = frozenset({"study", "cooking"})
DISPLAY_DIR = Path(__file__).resolve().parents[1] / "raspberry_pi/kiosk/display"


class KioskBridge:
    def __init__(self, character_id: str = "study") -> None:
        if character_id not in CHARACTERS:
            raise ValueError("Kiosk character must be study or cooking")
        self.state = {
            "type": "state", "character_id": character_id,
            "mode": "connecting", "notice": "", "pending_character_id": None,
            "gesture": "off", "gesture_test": False,
            "pir": "off",
            "proactive": "꺼짐",
        }
        self._requested_character: str | None = None
        self._server: Server | None = None
        self._clients: set[ServerConnection] = set()
        self.port = UI_PORT

    @property
    def character_id(self) -> str:
        return str(self.state["character_id"])

    def update(self, **changes: object) -> None:
        if all(self.state.get(key) == value for key, value in changes.items()):
            return
        self.state.update(changes)
        broadcast(self._clients, json.dumps(self.state, ensure_ascii=False))

    def activate_character(self, character_id: str) -> None:
        if character_id not in CHARACTERS:
            raise ValueError("Unsupported character")
        changes: dict[str, object] = {"character_id": character_id}
        if self.state["pending_character_id"] == character_id:
            changes["pending_character_id"] = None
        self.update(**changes)

    def take_character_request(self) -> str | None:
        requested = self._requested_character
        self._requested_character = None
        return requested

    async def start(self, port: int = UI_PORT) -> None:
        self._server = await serve(
            self._handle_client, "127.0.0.1", port,
            process_request=self._http_request,
            max_size=1024, max_queue=8, compression=None, close_timeout=1,
        )
        self.port = self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _http_request(self, connection: ServerConnection, request: Request) -> Response | None:
        hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        if request.headers.get("Host") not in hosts:
            return connection.respond(403, "Local kiosk only\n")
        path = unquote(urlsplit(request.path).path)
        if path == "/ws":
            if request.headers.get("Origin") not in {f"http://{host}" for host in hosts}:
                return connection.respond(403, "Invalid kiosk origin\n")
            return None
        relative = path.lstrip("/") or "index.html"
        target = (DISPLAY_DIR / relative).resolve()
        # Serve only UI assets, never project files, configuration or scripts.
        allowed = relative in {"index.html", "app.js", "style.css", "characters.js"}
        allowed = allowed or relative.startswith("assets/characters/")
        if not allowed or not target.is_relative_to(DISPLAY_DIR) or not target.is_file():
            return connection.respond(404, "Not found\n")
        body = target.read_bytes()
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        return Response(200, "OK", Headers({
            "Content-Type": mime, "Content-Length": str(len(body)),
            # This WebSocket server handles one HTTP asset per connection.
            # Chromium must not reuse it as an HTTP keep-alive connection.
            "Connection": "close",
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        }), body)

    async def _handle_client(self, socket: ServerConnection) -> None:
        self._clients.add(socket)
        try:
            await socket.send(json.dumps(self.state, ensure_ascii=False))
            async for raw in socket:
                try:
                    message = json.loads(raw)
                    if isinstance(message, dict) and message.get('type') == 'set_gesture_test':
                        if self.state['mode'] != 'idle' or type(message.get('enabled')) is not bool:
                            raise ValueError('Camera test is only available while idle')
                        self.update(gesture_test=message['enabled'])
                        continue
                    if not isinstance(message, dict) or message.get("type") != "set_character":
                        raise ValueError("Unsupported command")
                    character_id = message.get("character_id")
                    if not isinstance(character_id, str) or character_id not in CHARACTERS:
                        raise ValueError("Unsupported character")
                except (ValueError, UnicodeError):
                    await socket.send(json.dumps({"type": "error", "message": "캐릭터 선택을 확인해 주세요."}))
                    continue
                # Latest selection wins; reconnecting browsers never submit a default.
                self._requested_character = character_id
                self.update(pending_character_id=character_id)
        except ConnectionClosed:
            pass
        finally:
            self._clients.discard(socket)


async def wait_for_wake(wake_detector: object, ui: KioskBridge, gesture_factory=None, proactive=None) -> str:
    """Apply idle selections without cancelling or reopening the wakeword mic."""
    task = asyncio.create_task(wake_detector.wait_for_wake_phrase())
    diagnostic = None
    try:
        while not task.done():
            if proactive is not None:
                ui.update(gesture=proactive.camera.display_state())
                if proactive.take_offer() is not None:
                    return '__proactive__'
            if proactive is None and ui.state.get('gesture_test') and diagnostic is None:
                diagnostic = gesture_factory() if gesture_factory else None
                if diagnostic is None:
                    ui.update(gesture_test=False, gesture='error')
                else:
                    diagnostic.start()
            elif not ui.state.get('gesture_test') and diagnostic is not None:
                await asyncio.to_thread(diagnostic.close)
                diagnostic = None
                ui.update(gesture='off')
            if diagnostic is not None:
                ui.update(gesture=diagnostic.display_state())
            if requested := ui.take_character_request():
                ui.activate_character(requested)
            await asyncio.wait({task}, timeout=0.1)
        if requested := ui.take_character_request():
            ui.activate_character(requested)
        return await task
    finally:
        if diagnostic is not None:
            await asyncio.to_thread(diagnostic.close)
        ui.update(gesture_test=False, gesture='off')
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
