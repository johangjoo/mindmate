"""Dedicated local product window. No test-console routes, logs or credentials."""
from __future__ import annotations

import asyncio
import base64
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import STATE, HOST
from .configuration import ProductConfigError, load_product_config
from .camera import Camera, Opportunities
from .conversation import Conversation
from avatar_client import AvatarSync
from reply_language import LanguageSettings
from ui_bridge import KioskBridge, Headers, Response

PORT = 18779
WEB = Path(__file__).parent / 'web'
TYPES = {'index.html': 'text/html; charset=utf-8', 'app.js': 'text/javascript; charset=utf-8',
         'style.css': 'text/css; charset=utf-8', 'lake.svg': 'image/svg+xml', 'icon.svg': 'image/svg+xml'}


def reply(content, mime):
    return Response(200, 'OK', Headers({
        'Content-Length': str(len(content)), 'Content-Type': mime, 'Connection': 'close',
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'DENY', 'Cross-Origin-Resource-Policy': 'same-origin',
        'Referrer-Policy': 'no-referrer', 'Permissions-Policy': 'camera=(), microphone=()',
        'Content-Security-Policy': "default-src 'self'; object-src 'none'; base-uri 'none'; "
                                   "frame-ancestors 'none'; form-action 'none'; connect-src 'self'",
    }), content)


class ProductWindow(KioskBridge):
    identity = b'mindmate-product-1'

    def __init__(self, state_dir=STATE):
        self.state_dir = state_dir
        super().__init__('study', pi_mode=True, settings_path=state_dir / 'settings.json')
        self.camera = Camera(self)
        self.auto_shutdown = asyncio.Event()
        self.last_client = None
        self.task = self.engine = self.scene = self.avatars = None
        self.session_lock = asyncio.Lock()
        self.update(mode='idle', configured=False, account_ready=False, camera_enabled=False,
                    wake_enabled=False, wake_status='off', auto_enabled=False, scene_auto=False,
                    tts_status='확인 전', tts_model=None, setup_error='', account_status='확인 전',
                    presence_available=all((HOST/'gesture/models'/s).is_file()
                        for s in ('mobilenet.prototxt', 'mobilenet.caffemodel')))

    def _http_request(self, connection, request):
        path = urlsplit(request.path).path
        if (request.headers.get('Host') != f'127.0.0.1:{self.port}' or
                request.headers.get('Sec-Fetch-Site') in ('cross-site', 'same-site')):
            return connection.respond(403, 'Local window only\n')
        if path == '/ws':
            if request.headers.get('Origin') != f'http://127.0.0.1:{self.port}':
                return connection.respond(403, 'Local window only\n')
            return super()._http_request(connection, request)
        if path == '/product':
            return reply(self.identity, 'text/plain')
        if path == '/preview.jpg' and self.camera.worker:
            frame = self.camera.worker.latest_frame()
            if (request.headers.get('Sec-Fetch-Site') == 'same-origin' and frame and
                    0 <= time.monotonic() - frame['captured_at'] <= 2):
                return reply(base64.b64decode(frame['jpeg'], validate=True), 'image/jpeg')
        if path.startswith(('/avatar/', '/assets/characters/study/')):
            return super()._http_request(connection, request)
        return self._resource(connection, request, path[1:] or 'index.html')

    def _resource(self, connection, request, name):
        if name in TYPES:
            return reply((WEB / name).read_bytes(), TYPES[name])
        return connection.respond(404, 'Not found\n')

    async def _handle_client(self, socket):
        try:
            await super()._handle_client(socket)
        finally:
            if not self._clients:
                self.last_client = time.monotonic()

    async def configure(self):
        if self.engine:
            return
        try:
            config = load_product_config()
        except ProductConfigError as exc:
            self.update(setup_error=str(exc))
            return
        self.scene = Opportunities(self, config, self.camera)
        self.languages = LanguageSettings.configure(config, self)
        self.avatars = AvatarSync.from_config(config, self, cache_root=self.state_dir/'avatar', poll_seconds=8)
        self.avatars.start()
        self.engine = Conversation(config, self, self.camera)
        self.task = asyncio.create_task(self.engine.run())
        self.update(configured=True, setup_error='', account_status='확인 중')

    async def _pi_command(self, message):
        cmd = message.get('type')
        enabled = message.get('enabled')
        async with self.session_lock:
            if cmd == 'setup_check':
                await self.configure()
                return True
            if not self.engine or not self.task or self.task.done():
                raise ValueError
            if cmd in ('wake', 'wake_check', 'camera', 'auto') and type(enabled) is not bool:
                raise ValueError
            if cmd == 'start':
                self.engine.start()
            elif cmd == 'end':
                self.engine.end()
            elif cmd == 'stop':
                if self.state['mode'] in ('speaking', 'thinking'):
                    self.camera.interrupt()
            elif cmd == 'wake':
                self.engine.set_wake(enabled)
            elif cmd == 'wake_check':
                await self.engine.set_wake_check(enabled)
            elif cmd == 'camera':
                if enabled:
                    index = message.get('index', 0)
                    if type(index) is not int or index not in range(5):
                        raise ValueError
                    await self.camera.enable(index)
                else:
                    await self.scene.stop()
                    await self.camera.disable()
            elif cmd == 'auto':
                if enabled:
                    if not self.state['presence_available'] or self.state['gesture'] in ('off','starting','error','stale'):
                        raise ValueError
                    self.scene.toggle(True)
                else:
                    await self.scene.stop()
            elif cmd == 'dismiss':
                self.update(notice='')
            elif cmd in ('set_memory_enabled','set_proactive_frequency','set_response_language',
                         'request_scene_analysis'):
                if cmd == 'request_scene_analysis' and (
                        not self.camera.worker or self.state['gesture'] in ('error', 'starting', 'stale')):
                    raise ValueError
                return await super()._pi_command(message)
            else:
                raise ValueError
            return True

    async def serve_window(self):
        opened = time.monotonic()
        try:
            # Do not open a microphone or webcam just because a window launched.
            while not self.auto_shutdown.is_set():
                if not self._clients:
                    if (self.last_client and time.monotonic() - self.last_client > 2.5
                            or not self.last_client and time.monotonic() - opened > 60):
                        break
                else:
                    if not self.engine and not self.state['setup_error']:
                        await self.configure()
                    if self.task and self.task.done():
                        self.update(configured=False, setup_error='앱을 닫고 다시 실행해 주세요.')
                    elif self.engine and not self.session_lock.locked():
                        self.camera.sample()
                        if not (self.state.get('wake_testing') and self.state['auto_enabled']):
                            await self.scene.tick(self.engine)
                await asyncio.sleep(.10)
        finally:
            await self.shutdown()

    async def shutdown(self):
        await super().close()
        if self.engine:
            self.engine.end()
            await self.engine.close()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        if self.scene:
            await self.scene.stop()
        await self.camera.disable()
        if self.avatars:
            await self.avatars.close()
        if self.languages:
            await self.languages.close()


def product_environment():
    # These settings affect this process and its camera subprocess only.
    os.environ.update(MINDMATE_PROFILE='pi', MINDMATE_PI_SCENE_VARIANT='v3_5',
                      MINDMATE_GESTURE_HOLD_SECONDS='0.6',
                      MINDMATE_MEMORY_OUTBOX_DIR=str(STATE / 'outbox'),
                      MINDMATE_HOST_ROOT=str(HOST))
