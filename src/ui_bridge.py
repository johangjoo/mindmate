"""Loopback-only kiosk HTTP/WebSocket bridge; contains no user data or keys."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from websockets.asyncio.server import Server, ServerConnection, broadcast, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response


UI_PORT = 8766  # CosyVoice uses 8765.
CHARACTERS = frozenset({"study", "cooking"})
DISPLAY_DIR = Path(__file__).resolve().parents[1] / "raspberry_pi/kiosk/display"


def _poweroff_pi() -> bool:
    """Request an orderly OS shutdown without prompting or cutting power."""
    try:
        if not Path("/proc/device-tree/model").read_bytes().startswith(b"Raspberry Pi "):
            return False
        result = subprocess.run(
            ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "poweroff"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=6, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class KioskBridge:
    def __init__(self, character_id: str = "study", *, pi_mode=False, settings_path=None) -> None:
        if character_id not in CHARACTERS:
            raise ValueError("Kiosk character must be study or cooking")
        self.state = {
            "type": "state", "character_id": character_id,
            "mode": "connecting", "notice": "", "pending_character_id": None,
            "gesture": "off", "gesture_test": False,
            "pir": "off",
            "proactive": "꺼짐",
            "avatar": None, "avatar_scope": None, "avatar_selection_version": None,
            "avatar_status": "default", "avatar_notice": "",
        }
        self._avatar_assets: dict[str, bytes] = {}
        self.pi_mode = pi_mode
        self.settings = None
        self.save_server_frequency = None
        self.languages = None
        self._scene_requested = False
        if pi_mode:
            from config import read_bool_env
            from pi_settings import PiSettings
            self.settings = PiSettings(settings_path)
            try:
                settings = self.settings.load()
                settings_error = ''
            except (OSError, ValueError, TypeError):
                # An unreadable OFF setting must never silently enable saving.
                settings = dict(memory_enabled=False, proactive_frequency='high')
                settings_error = '설정을 읽지 못해 대화 저장을 껐습니다. 저장 설정을 다시 선택해 주세요.'
            self.state.update(settings, pi_mode=True, wake_seq=0, tts_model='qwen-1.7b', tts_status='checking',
                              proactive_method=None, memory_status='idle', memory_pending_count=None,
                              scene_status='idle', scene_notice='', scene_judgement=None, intervention_state='idle',
                              scene_auto=(read_bool_env('MINDMATE_PROACTIVE_ENABLED', False)
                                          and read_bool_env('MINDMATE_PROACTIVE_SPEAK', False)),
                              camera_preview=None, notice=settings_error)
        self._requested_character: str | None = None
        self._server: Server | None = None
        self._clients: set[ServerConnection] = set()
        self._shutdown_pending = False
        self.port = UI_PORT

    @property
    def character_id(self) -> str:
        return str(self.state["character_id"])

    def update(self, **changes: object) -> None:
        if all(key in self.state and self.state[key] == value for key, value in changes.items()):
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

    def set_avatar_assets(self, scope: str, assets: dict[str, bytes]) -> None:
        """Serve only this account's verified bytes, never URL-derived files."""
        if not re.fullmatch(r"[0-9a-f]{64}", scope):
            raise ValueError("Invalid avatar scope")
        pattern = rf"/avatar/{scope}/[0-9a-f]{{32}}/(?:idle|talk_1|talk_2)\.png\?v=[0-9a-f]{{64}}"
        if len(assets) > 3 or any(not re.fullmatch(pattern, path) or not isinstance(data, bytes)
                                  or len(data) > 8 * 1024 * 1024 for path, data in assets.items()):
            raise ValueError("Invalid avatar assets")
        self._avatar_assets = dict(assets)

    def take_character_request(self) -> str | None:
        requested = self._requested_character
        self._requested_character = None
        return requested

    def take_scene_request(self) -> bool:
        requested, self._scene_requested = self._scene_requested, False
        return requested

    async def _pi_command(self, message):
        kind = message.get('type')
        if kind == "set_response_language" and self.pi_mode and self.languages:
            await self.languages.save(message.get("language"), message.get("version"))
            return True
        if kind not in {'set_memory_enabled', 'set_proactive_frequency', 'request_scene_analysis'}:
            return False
        if not self.pi_mode or self.state['mode'] != 'idle':
            raise ValueError('대화를 마친 뒤 설정해 주세요.')
        if kind == 'request_scene_analysis':
            if self.state.get('scene_status') in {'collecting', 'analyzing', 'draining'}:
                raise ValueError('분석이 끝난 뒤 다시 실행해 주세요.')
            self._scene_requested = True
            self.update(scene_notice='분석 준비 중')
            return True
        values = {key: self.state[key] for key in ('memory_enabled', 'proactive_frequency')}
        if kind == 'set_memory_enabled':
            if type(message.get('enabled')) is not bool:
                raise ValueError('저장 설정을 확인해 주세요.')
            values['memory_enabled'] = message['enabled']
        else:
            from pi_settings import FREQUENCIES
            frequency = message.get('frequency')
            if not isinstance(frequency, str) or frequency not in FREQUENCIES:
                raise ValueError('빈도를 확인해 주세요.')
            if self.save_server_frequency is not None:
                await self.save_server_frequency(frequency, message.get('settings_version'))
                return True
            values['proactive_frequency'] = frequency
        try:
            self.settings.save(values)
        except OSError as exc:
            raise ValueError('설정을 저장하지 못했습니다.') from exc
        self.update(**values)
        return True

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
        if path.startswith("/avatar/"):
            if request.headers.get("Sec-Fetch-Site") == "cross-site":
                return connection.respond(403, "Local kiosk only\n")
            body = self._avatar_assets.get(request.path)
            if body is None:
                return connection.respond(404, "Not found\n")
            return Response(200, "OK", Headers({
                "Content-Type": "image/png", "Content-Length": str(len(body)),
                "Connection": "close", "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            }), body)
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
            "X-Frame-Options": "DENY",
        }), body)

    async def _request_poweroff(self, message: dict) -> bool:
        if (not self.pi_mode or self._shutdown_pending
                or message != {"type": "robot_poweroff", "confirm": "poweroff"}):
            return False
        self._shutdown_pending = True
        accepted = False
        try:
            accepted = await asyncio.to_thread(_poweroff_pi)
            return accepted
        finally:
            self._shutdown_pending = accepted

    async def _handle_client(self, socket: ServerConnection) -> None:
        self._clients.add(socket)
        try:
            await socket.send(json.dumps(self.state, ensure_ascii=False))
            async for raw in socket:
                try:
                    message = json.loads(raw)
                    if isinstance(message, dict) and message.get("type") == "robot_poweroff":
                        ok = await self._request_poweroff(message)
                        await socket.send(json.dumps({"type": "robot_poweroff_result", "ok": ok}))
                        continue
                    if isinstance(message, dict) and await self._pi_command(message):
                        continue
                    if isinstance(message, dict) and message.get('type') == 'set_gesture_test':
                        if self.state['mode'] != 'idle' or type(message.get('enabled')) is not bool:
                            raise ValueError('Camera test is only available while idle')
                        self.update(gesture_test=message['enabled'])
                        continue
                    if not isinstance(message, dict) or message.get("type") != "set_character":
                        raise ValueError("Unsupported command")
                    if self.pi_mode:
                        raise ValueError('공통 기억을 사용합니다.')
                    character_id = message.get("character_id")
                    if not isinstance(character_id, str) or character_id not in CHARACTERS:
                        raise ValueError("Unsupported character")
                except (ValueError, UnicodeError):
                    await socket.send(json.dumps({"type": "error", "message": "요청을 적용하지 못했습니다. 대기 상태와 설정값을 확인해 주세요."}))
                    continue
                # Latest selection wins; reconnecting browsers never submit a default.
                self._requested_character = character_id
                self.update(pending_character_id=character_id)
        except ConnectionClosed:
            pass
        finally:
            self._clients.discard(socket)


async def wait_for_wake(wake_detector: object, ui: KioskBridge, gesture_factory=None, proactive=None, scene=None) -> str:
    """Apply idle selections without cancelling or reopening the wakeword mic."""
    task = asyncio.create_task(wake_detector.wait_for_wake_phrase())
    diagnostic = None
    preview_at = 0.0
    try:
        while not task.done():
            if scene is not None:
                await scene.tick(diagnostic)
            # A wake phrase completed during scene.tick wins over an old offer.
            if task.done():
                break
            if proactive is not None:
                ui.update(gesture=proactive.camera.display_state())
                if proactive.take_offer() is not None:
                    return '__proactive__'
            needs_camera = ui.state.get('gesture_test') or (scene is not None and scene.needs_camera)
            if proactive is None and needs_camera and diagnostic is None:
                diagnostic = gesture_factory() if gesture_factory else None
                if diagnostic is None:
                    ui.update(gesture_test=False, gesture='error')
                else:
                    if ui.pi_mode:
                        diagnostic.share_frames = True
                    diagnostic.start()
            elif not needs_camera and diagnostic is not None:
                await asyncio.to_thread(diagnostic.close)
                diagnostic = None
                ui.update(gesture='off', camera_preview=None)
            if diagnostic is not None:
                ui.update(gesture=diagnostic.display_state())
            # The automatic runtime owns its camera across wake/session changes.
            # Preview is an explicit local UI choice, independent of analysis.
            preview_camera = proactive.camera if proactive is not None else diagnostic
            if ui.pi_mode and time.monotonic() - preview_at >= .5:
                preview_at = time.monotonic()
                frame = (preview_camera.latest_frame() if ui.state.get('gesture_test')
                         and hasattr(preview_camera, 'latest_frame') else None)
                jpeg = frame.get('jpeg') if frame else None
                fresh = frame and 0 <= preview_at - frame.get('captured_at', -1e9) <= 2
                preview = 'data:image/jpeg;base64,' + jpeg if fresh and isinstance(jpeg, str) and len(jpeg) <= 800000 else None
                ui.update(camera_preview=preview)
            if requested := ui.take_character_request():
                ui.activate_character(requested)
            await asyncio.wait({task}, timeout=0.1)
        if requested := ui.take_character_request():
            ui.activate_character(requested)
        phrase = await task
        if ui.pi_mode and phrase and phrase != '__proactive__':
            # Signal a new detection without sending the phrase to the kiosk.
            ui.update(wake_seq=ui.state['wake_seq'] + 1)
        return phrase
    finally:
        if scene is not None:
            await scene.cancel('conversation_started')
        ui.take_scene_request()
        if diagnostic is not None:
            await asyncio.to_thread(diagnostic.close)
        ui.update(gesture_test=False, gesture='off', camera_preview=None)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
