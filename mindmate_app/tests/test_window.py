"""Product boundary tests: temporary settings, fake engines and mock HTTP only."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

from mindmate_app import app, camera as camera_module, setup_demo
from ui_bridge import Headers, Request, Response


class UI:
    def __init__(self):
        self.state = {"mode": "idle", "gesture": "off", "auto_enabled": False}
        self.save_server_frequency = None
        self.take_scene_request = Mock(return_value=False)

    def update(self, **changes):
        self.state.update(changes)


class Worker:
    def __init__(self):
        self.error = None
        self.command = []
        self.frame = None
        self.share_frames = False
        self.display = "none"
        self.start = Mock()
        self.close = Mock()
        self.take_stop = Mock(return_value=False)

    def display_state(self):
        return self.display

    def latest_frame(self):
        return self.frame


class Socket:
    def __init__(self, messages):
        self.messages = list(messages)
        self.sent = []

    async def send(self, value):
        self.sent.append(json.loads(value))

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.messages:
            raise StopAsyncIteration
        return self.messages.pop(0)


class LocalConnection:
    def respond(self, status, text):
        return Response(status, "test response", Headers(), text.encode("utf-8"))


class WindowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.object(app, "HOST", self.root / "host"))
        self.enterContext(patch.object(app, "WEB", self.root / "web"))
        self.enterContext(patch.dict(os.environ, {
            "MINDMATE_PROACTIVE_ENABLED": "false", "MINDMATE_PROACTIVE_SPEAK": "false"}))
        self.enterContext(patch("ui_bridge.broadcast"))
        self.enterContext(patch.object(app, "load_product_config", side_effect=AssertionError("Live config prohibited")))
        (self.root / "web").mkdir()
        (self.root / "web/index.html").write_text("<main>test window</main>", encoding="utf-8")
        self.window = app.ProductWindow(self.root / "state")
        self.window.port = 18779
        self.engine = Mock()
        self.window.engine = self.engine
        self.window.task = Mock(done=Mock(return_value=False))
        self.scene = types.SimpleNamespace(stop=AsyncMock(), toggle=Mock())
        self.window.scene = self.scene

    def request(self, path="/", *, host="127.0.0.1:18779", site=None, origin=None):
        headers = Headers({"Host": host})
        if site is not None:
            headers["Sec-Fetch-Site"] = site
        if origin is not None:
            headers["Origin"] = origin
        return self.window._http_request(LocalConnection(), Request(path, headers))

    def test_window_never_inherits_automatic_device_opt_in(self):
        with patch.dict(os.environ, {"MINDMATE_PROACTIVE_ENABLED": "true", "MINDMATE_PROACTIVE_SPEAK": "true"}):
            window = app.ProductWindow(self.root / "other-state")
        for field in ("configured", "camera_enabled", "wake_enabled", "auto_enabled", "scene_auto"):
            self.assertIs(window.state[field], False)
        self.assertIsNone(window.camera.worker)
        self.assertIsNone(window.engine)

    def test_http_rejects_remote_host_and_cross_site_requests(self):
        for host in ("evil.invalid:18779", "localhost:18779", "127.0.0.1:8000", "127.0.0.1:18779.evil.invalid"):
            with self.subTest(host=host):
                self.assertEqual(self.request(host=host).status_code, 403)
        for site in ("cross-site", "same-site"):
            with self.subTest(site=site):
                self.assertEqual(self.request(site=site).status_code, 403)

    def test_websocket_requires_exact_loopback_origin(self):
        for origin in (None, "null", "https://evil.invalid", "http://localhost:18779", "http://127.0.0.1:8000"):
            with self.subTest(origin=origin):
                self.assertEqual(self.request("/ws", origin=origin).status_code, 403)
        self.assertIsNone(self.request("/ws", origin="http://127.0.0.1:18779"))
        self.assertEqual(self.request("/ws", origin="http://127.0.0.1:18779", site="cross-site").status_code, 403)

    def test_local_assets_have_protective_headers_and_no_file_exposure(self):
        response = self.request()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertIn("camera=(), microphone=()", response.headers["Permissions-Policy"])
        self.assertEqual(self.request("/product").body, b"mindmate-product-1")
        for path in ("/.env", "/../.env", "/%2e%2e/.env", "/configuration.py", "/api/config", "/settings.json"):
            self.assertEqual(self.request(path).status_code, 404)

    def test_preview_requires_same_origin_and_fresh_frame(self):
        worker = Worker()
        self.window.camera.worker = worker
        worker.frame = {"jpeg": base64.b64encode(b"mock jpeg").decode(), "captured_at": 100.0}
        with patch.object(app.time, "monotonic", return_value=100.5):
            self.assertEqual(self.request("/preview.jpg").status_code, 404)
            self.assertEqual(self.request("/preview.jpg", site="same-origin").body, b"mock jpeg")
        for now in (99.0, 102.01):
            with patch.object(app.time, "monotonic", return_value=now):
                self.assertEqual(self.request("/preview.jpg", site="same-origin").status_code, 404)
        self.window.camera.worker = None
        self.assertEqual(self.request("/preview.jpg", site="same-origin").status_code, 404)

    async def test_websocket_invalid_commands_are_safe_and_client_is_removed(self):
        messages = ["not-json", "[]", json.dumps({"type": "set_character", "character_id": "cooking"}),
                    json.dumps({"type": "set_gesture_test", "enabled": True}),
                    json.dumps({"type": "camera", "enabled": "true", "api_key": "fake-private-token"})]
        socket = Socket(messages)
        await self.window._handle_client(socket)
        self.assertEqual(socket.sent[0]["type"], "state")
        errors = [item for item in socket.sent if item.get("type") == "error"]
        self.assertEqual(len(errors), len(messages))
        self.assertNotIn("fake-private-token", json.dumps(socket.sent))
        self.assertEqual(self.window.character_id, "study")
        self.assertFalse(self.window._clients)
        self.assertIsNotNone(self.window.last_client)

    async def test_start_end_and_wake_only_follow_explicit_commands(self):
        self.engine.start.assert_not_called()
        for cmd in ("start", "end"):
            self.assertTrue(await self.window._pi_command({"type": cmd}))
        await self.window._pi_command({"type": "wake", "enabled": True})
        self.engine.start.assert_called_once_with()
        self.engine.end.assert_called_once_with()
        self.engine.set_wake.assert_called_once_with(True)
        self.engine.set_wake_check = AsyncMock()
        await self.window._pi_command({"type": "wake_check", "enabled": True})
        self.engine.set_wake_check.assert_awaited_once_with(True)
        for cmd in ("wake", "wake_check", "camera", "auto"):
            for invalid in (1, "true", None):
                with self.assertRaises(ValueError):
                    await self.window._pi_command({"type": cmd, "enabled": invalid})

    async def test_stopped_engine_cannot_accept_session_or_settings_commands(self):
        self.window.task.done.return_value = True
        for cmd in ({"type": "start"}, {"type": "camera", "enabled": True},
                    {"type": "set_memory_enabled", "enabled": False}):
            with self.assertRaises(ValueError):
                await self.window._pi_command(cmd)
        self.engine.start.assert_not_called()

    async def test_stop_button_only_interrupts_an_active_response(self):
        interrupt = Mock()
        self.window.camera.interrupt = interrupt
        for mode in ("idle", "listening", "connecting", "saving"):
            self.window.update(mode=mode)
            await self.window._pi_command({"type": "stop"})
        interrupt.assert_not_called()
        for mode in ("thinking", "speaking"):
            self.window.update(mode=mode)
            await self.window._pi_command({"type": "stop"})
        self.assertEqual(interrupt.call_count, 2)

    async def test_camera_indices_and_disable_order(self):
        order = []
        self.window.camera.enable = AsyncMock()
        self.window.camera.disable = AsyncMock(side_effect=lambda: order.append("camera"))
        self.scene.stop = AsyncMock(side_effect=lambda: order.append("scene"))
        for invalid in (-1, 5, True, "0"):
            with self.assertRaises(ValueError):
                await self.window._pi_command({"type": "camera", "enabled": True, "index": invalid})
        self.window.camera.enable.assert_not_called()
        await self.window._pi_command({"type": "camera", "enabled": True, "index": 2})
        self.window.camera.enable.assert_awaited_once_with(2)
        await self.window._pi_command({"type": "camera", "enabled": False})
        self.assertEqual(order, ["scene", "camera"])

    async def test_auto_rejects_missing_presence_model_or_unready_camera(self):
        self.window.update(presence_available=False, gesture="none")
        with self.assertRaises(ValueError):
            await self.window._pi_command({"type": "auto", "enabled": True})
        self.window.update(presence_available=True)
        for gesture in ("off", "starting", "error", "stale"):
            self.window.update(gesture=gesture)
            with self.assertRaises(ValueError):
                await self.window._pi_command({"type": "auto", "enabled": True})
        self.scene.toggle.assert_not_called()
        self.window.update(gesture="none")
        await self.window._pi_command({"type": "auto", "enabled": True})
        self.scene.toggle.assert_called_once_with(True)
        await self.window._pi_command({"type": "auto", "enabled": False})
        self.scene.stop.assert_awaited_once()

    async def test_local_settings_are_validated_and_only_written_to_temporary_state(self):
        await self.window._pi_command({"type": "set_memory_enabled", "enabled": False})
        await self.window._pi_command({"type": "set_proactive_frequency", "frequency": "medium"})
        saved = json.loads((self.root / "state/settings.json").read_text())
        self.assertEqual(saved, {"memory_enabled": False, "proactive_frequency": "medium"})
        for message in ({"type": "set_memory_enabled", "enabled": "true"},
                        {"type": "set_proactive_frequency", "frequency": "unsupported"}):
            with self.assertRaises(ValueError):
                await self.window._pi_command(message)
        self.window.update(mode="speaking")
        with self.assertRaises(ValueError):
            await self.window._pi_command({"type": "set_memory_enabled", "enabled": True})
        self.assertFalse(self.window.state["memory_enabled"])

    async def test_language_command_uses_account_settings_version(self):
        self.window.languages = types.SimpleNamespace(save=AsyncMock())
        await self.window._pi_command({"type": "set_response_language", "language": "ja", "version": 4})
        self.window.languages.save.assert_awaited_once_with("ja", 4)

    async def test_manual_scene_rejects_absent_or_unready_camera(self):
        with self.assertRaises(ValueError):
            await self.window._pi_command({"type": "request_scene_analysis"})
        self.window.camera.worker = Worker()
        for state in ("error", "starting", "stale"):
            self.window.update(gesture=state)
            with self.assertRaises(ValueError):
                await self.window._pi_command({"type": "request_scene_analysis"})
        self.window.update(gesture="none")
        await self.window._pi_command({"type": "request_scene_analysis"})
        self.assertTrue(self.window.take_scene_request())

    async def test_setup_error_is_safe_and_does_not_construct_clients(self):
        self.window.engine = self.window.task = None
        with patch.object(app, "load_product_config", side_effect=app.ProductConfigError("전시 계정 연결 설정이 필요합니다.")), \
                patch.object(app, "Conversation") as engine, patch.object(app, "Opportunities") as scene:
            await self.window._pi_command({"type": "setup_check"})
        self.assertEqual(self.window.state["setup_error"], "전시 계정 연결 설정이 필요합니다.")
        engine.assert_not_called()
        scene.assert_not_called()


class CameraConsentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.object(camera_module, "HOST", self.root))
        self.ui = UI()
        self.camera = camera_module.Camera(self.ui)

    def models(self, *names):
        root = self.root / "gesture/models"
        root.mkdir(parents=True, exist_ok=True)
        for name in names:
            (root / name).write_bytes(b"mock model marker")

    def manual(self):
        return types.SimpleNamespace(needs_camera=False, work=None,
                                     tick=AsyncMock(), cancel=AsyncMock(), close=AsyncMock())

    def opportunities(self, manual):
        cfg = types.SimpleNamespace(memory_server_url="https://unused.invalid", memory_user_id="demo_account",
                                    memory_api_key="mock-key")
        with patch("pi_scene.PiSceneAnalysis", return_value=manual):
            return camera_module.Opportunities(self.ui, cfg, self.camera)

    def test_session_start_and_close_do_not_open_or_close_a_camera(self):
        with patch.object(camera_module, "GestureInput") as factory:
            self.camera.start()
            self.camera.close()
        factory.assert_not_called()
        self.assertIsNone(self.camera.worker)

    async def test_camera_enable_is_explicit_single_owner_and_disable_releases_it(self):
        self.models("hand_landmarker.task")
        worker = Worker()
        with patch.object(camera_module, "GestureInput", return_value=worker) as factory:
            await self.camera.enable(2)
            await self.camera.enable(3)
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(factory.call_args.kwargs["camera"], "opencv")
        self.assertEqual(factory.call_args.kwargs["index"], 2)
        self.assertTrue(worker.share_frames)
        worker.start.assert_called_once()
        self.camera.close()
        worker.close.assert_not_called()
        await self.camera.disable()
        worker.close.assert_called_once()
        self.assertIsNone(self.camera.worker)
        self.assertFalse(self.ui.state["camera_enabled"])

    async def test_missing_hand_model_cannot_open_camera(self):
        with patch.object(camera_module, "GestureInput") as factory:
            with self.assertRaises(ValueError):
                await self.camera.enable()
        factory.assert_not_called()
        self.assertIsNone(self.camera.worker)

    def test_stop_button_is_single_use_fresh_and_session_scoped(self):
        for now, not_before, expected in ((100.3, 99, True), (100.6, 99, False), (99, 99, False), (100.1, 101, False)):
            with patch.object(camera_module.time, "monotonic", return_value=100):
                self.camera.interrupt()
            with patch.object(camera_module.time, "monotonic", return_value=now):
                self.assertEqual(bool(self.camera.take_stop(not_before=not_before)), expected)
                self.assertFalse(self.camera.take_stop(not_before=not_before))

    def test_camera_stop_preserves_response_start_boundary(self):
        worker = Worker()
        self.camera.worker = worker
        worker.take_stop.return_value = True
        self.assertTrue(self.camera.take_stop(not_before=42.5))
        worker.take_stop.assert_called_once_with(not_before=42.5)

    def test_stale_future_and_error_frames_do_not_report_motion(self):
        worker = Worker()
        self.camera.worker = worker
        for captured, error in ((97, None), (101, None), (100, "mock camera failure")):
            worker.frame = {"captured_at": captured, "signature": [255] * 64}
            worker.error = error
            with patch.object(camera_module.time, "monotonic", return_value=100):
                self.camera.sample()
            self.assertNotEqual(self.ui.state["pir"], "motion")
        self.assertEqual(self.ui.state["pir"], "error")

    async def test_automatic_runtime_is_not_created_without_explicit_enable(self):
        manual = self.manual()
        with patch.object(camera_module, "PiProactiveRuntime") as runtime, \
                patch.object(camera_module, "CompanionClient") as client:
            opportunities = self.opportunities(manual)
            opportunities.toggle(False)
            await opportunities.tick(Mock())
        runtime.assert_not_called()
        client.assert_not_called()
        manual.tick.assert_awaited_once_with(None)

    def test_automatic_runtime_prerequisites_fail_closed(self):
        self.models("mobilenet.prototxt", "mobilenet.caffemodel")
        for problem in ("missing_camera", "camera_error", "active_conversation", "manual_analysis", "missing_models"):
            with self.subTest(problem=problem):
                worker = Worker()
                self.camera.worker = None if problem == "missing_camera" else worker
                worker.error = "unavailable" if problem == "camera_error" else None
                self.ui.state["mode"] = "speaking" if problem == "active_conversation" else "idle"
                manual = self.manual()
                manual.needs_camera = problem == "manual_analysis"
                if problem == "missing_models":
                    (self.root / "gesture/models/mobilenet.caffemodel").unlink()
                opportunities = self.opportunities(manual)
                with patch.object(camera_module, "PiProactiveRuntime") as runtime, \
                        patch.object(camera_module, "CompanionClient") as client:
                    with self.assertRaises(ValueError):
                        opportunities.toggle(True)
                runtime.assert_not_called()
                client.assert_not_called()
                self.assertIsNone(opportunities.auto)

    async def test_opt_in_creates_scoped_runtime_and_stop_retains_camera_ownership(self):
        self.models("mobilenet.prototxt", "mobilenet.caffemodel")
        worker = Worker()
        self.camera.worker = worker
        manual = self.manual()
        opportunities = self.opportunities(manual)
        pending = asyncio.create_task(asyncio.Event().wait())
        runtime = types.SimpleNamespace(start=Mock(), task=pending, speak=True,
            scene=types.SimpleNamespace(work=None, close=AsyncMock()), take_offer=Mock(return_value=None))
        try:
            with patch.object(camera_module, "PiProactiveRuntime", return_value=runtime) as factory, \
                    patch.object(camera_module, "CompanionClient", return_value=object()) as client:
                opportunities.toggle(True)
            client.assert_called_once_with("https://unused.invalid", "demo_account", "mock-key", "mindmate-notebook-product")
            self.assertTrue(factory.call_args.kwargs["speak"])
            runtime.start.assert_called_once()
            self.assertTrue(self.ui.state["auto_enabled"])
            await opportunities.stop()
            self.assertFalse(runtime.speak)
            self.assertTrue(pending.cancelled())
            worker.close.assert_not_called()
            self.assertIs(self.camera.worker, worker)
            self.assertFalse(self.ui.state["auto_enabled"])
            manual.cancel.assert_awaited_once_with("camera_disabled")
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)


class PairingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "private/connection.json"
        self.key = "mock-exhibition-secret"

    def test_pairing_verifies_fixed_account_before_saving(self):
        calls = []
        def respond(request):
            calls.append(request)
            return httpx.Response(200, json={"user_id": "demo_account"})
        self.assertTrue(setup_demo.pair(self.key, self.path, transport=httpx.MockTransport(respond)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].method, "GET")
        self.assertEqual(str(calls[0].url), "https://api.example.invalid/users/demo_account")
        self.assertEqual(calls[0].headers["X-API-Key"], self.key)
        self.assertNotIn(self.key, str(calls[0].url))
        self.assertEqual(json.loads(self.path.read_text()), {
            "server_url": "https://api.example.invalid", "user_id": "demo_account", "api_key": self.key})

    def test_wrong_account_denied_auth_redirect_and_invalid_json_preserve_existing_profile(self):
        self.path.parent.mkdir()
        old = b'{"api_key":"mock-old-key"}'
        self.path.write_bytes(old)
        for response in (httpx.Response(403), httpx.Response(302, headers={"Location": "https://evil.invalid"}),
                         httpx.Response(200, json={"user_id": "personal"}), httpx.Response(200, json=[]),
                         httpx.Response(200, content=b"not-json")):
            calls = []
            def respond(request, result=response):
                calls.append(request)
                return result
            self.assertFalse(setup_demo.pair(self.key, self.path, transport=httpx.MockTransport(respond)))
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.path.read_bytes(), old)

    def test_network_failure_never_creates_profile(self):
        def fail(request):
            raise httpx.ReadTimeout("mock timeout", request=request)
        self.assertFalse(setup_demo.pair(self.key, self.path, transport=httpx.MockTransport(fail)))
        self.assertFalse(self.path.exists())

    def test_invalid_key_never_reaches_even_the_mock_transport(self):
        callback = Mock(side_effect=AssertionError("Invalid keys must not be sent"))
        for key in ("", "mock key", "mock\nkey", "mock\tkey", "키", "mock\x7fkey"):
            self.assertFalse(setup_demo.pair(key, self.path, transport=httpx.MockTransport(callback)))
        callback.assert_not_called()

    def test_failed_atomic_replace_keeps_existing_profile_and_removes_temporary_key(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"old connection")
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"user_id": "demo_account"}))
        with patch.object(setup_demo.os, "replace", side_effect=OSError("mock disk failure")):
            with self.assertRaises(OSError):
                setup_demo.pair(self.key, self.path, transport=transport)
        self.assertEqual(self.path.read_bytes(), b"old connection")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()
