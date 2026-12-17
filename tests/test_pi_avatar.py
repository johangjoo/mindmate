"""Synthetic PNG + mock transport only; no account, device or provider calls."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import httpx
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from avatar_client import AvatarSync, FRAMES, MAX_IMAGE_BYTES, _bundle_hash
from ui_bridge import KioskBridge


def png(color=30, width=768, height=768):
    def chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value) & 0xffffffff)
    raw = (b"\0" + bytes([color, 160, 200, 255]) * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def selection(version=1, avatar_id="a" * 32, data=None):
    data = data or png()
    return {"selection_version": version, "avatar": {"avatar_id": avatar_id, "name": "시험",
        "status": "ready", "revision": 1, "frames": {
            name: {"url": "https://untrusted.invalid/steal", "sha256": hashlib.sha256(data).hexdigest(),
                   "bytes": len(data), "width": 768, "height": 768} for name in FRAMES}}}


class PiAvatarTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.ui = KioskBridge(pi_mode=True, settings_path=self.root / "ui.json")
        self.body = png()
        self.selected = selection(data=self.body)
        self.requests = []
        self.failure = None
        self.clients = []
        self.syncs = []
        self.sync = self.make_sync()

    def make_sync(self, *, user="test-user", base="https://service.invalid", handler=None):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler or self.handle))
        self.clients.append(client)
        sync = AvatarSync(base, user, "mock-private-key", self.ui, cache_root=self.root, client=client)
        self.syncs.append(sync)
        return sync

    def handle(self, request):
        self.requests.append(request)
        if self.failure:
            response = self.failure(request)
            if response is not None:
                return response
        if request.url.path.endswith("/current"):
            return httpx.Response(200, json=self.selected)
        return httpx.Response(200, content=self.body)

    async def asyncTearDown(self):
        for sync in self.syncs:
            await sync.close()
        for client in self.clients:
            await client.aclose()
        self.directory.cleanup()

    async def test_fixed_authenticated_paths_and_three_frame_cache(self):
        await self.sync.poll_once()
        self.assertEqual(len(self.requests), 4)
        for request in self.requests:
            self.assertEqual(request.url.host, "service.invalid")
            self.assertEqual(request.headers["X-API-Key"], "mock-private-key")
        self.assertEqual([r.url.path for r in self.requests[1:]],
                         [f"/users/test-user/avatars/{'a' * 32}/assets/{name}.png" for name in FRAMES])
        self.assertEqual(self.ui.state["avatar_status"], "ready")
        self.assertEqual(len(self.ui._avatar_assets), 3)
        self.assertEqual(len(list(self.sync.account_root.rglob("*.png"))), 3)
        self.assertNotIn("mock-private-key", json.dumps(self.ui.state))
        self.assertNotIn("mock-private-key", (self.sync.account_root / "selection.json").read_text())
        self.requests.clear()
        await self.sync.poll_once()
        self.assertEqual(len(self.requests), 1)  # Metadata only when unchanged.

    async def test_restart_loads_only_verified_cache_then_offline_keeps_it(self):
        await self.sync.poll_once()
        again = self.make_sync()
        await again.load_cache()
        expected = copy.deepcopy(self.ui.state["avatar"])
        self.failure = lambda _: httpx.Response(503)
        await again.poll_once()
        self.assertEqual(self.ui.state["avatar"], expected)
        self.assertEqual(self.ui.state["avatar_status"], "error")

    async def test_partial_download_failure_preserves_previous_manifest_and_assets(self):
        await self.sync.poll_once()
        before = (self.sync.account_root / "selection.json").read_bytes()
        expected = copy.deepcopy(self.ui.state["avatar"])
        self.selected = selection(2, "b" * 32)
        self.failure = lambda request: httpx.Response(503) if "talk_1.png" in request.url.path else None
        await self.sync.poll_once()
        self.assertEqual(self.ui.state["avatar"], expected)
        self.assertEqual((self.sync.account_root / "selection.json").read_bytes(), before)

    async def test_atomic_manifest_failure_preserves_last_good(self):
        await self.sync.poll_once()
        before = (self.sync.account_root / "selection.json").read_bytes()
        self.selected = selection(2, "b" * 32)
        with patch("avatar_client.os.replace", side_effect=OSError("disk unavailable")):
            await self.sync.poll_once()
        self.assertEqual(self.ui.state["avatar"]["avatar_id"], "a" * 32)
        self.assertEqual((self.sync.account_root / "selection.json").read_bytes(), before)

    async def test_null_clear_persists_and_offline_restart_never_resurrects(self):
        await self.sync.poll_once()
        self.selected = {"selection_version": 2, "avatar": None}
        await self.sync.poll_once()
        self.assertIsNone(self.ui.state["avatar"])
        self.assertEqual(self.ui._avatar_assets, {})
        again = self.make_sync()
        await again.load_cache()
        self.failure = lambda _: httpx.Response(401)
        await again.poll_once()
        self.assertIsNone(self.ui.state["avatar"])

    async def test_null_clear_disk_failure_removes_old_pointer(self):
        await self.sync.poll_once()
        self.selected = {"selection_version": 2, "avatar": None}
        with patch("avatar_client.os.replace", side_effect=OSError("disk unavailable")):
            await self.sync.poll_once()
        self.assertIsNone(self.ui.state["avatar"])
        self.assertFalse((self.sync.account_root / "selection.json").exists())

    async def test_success_prunes_previous_bundle_only_after_commit(self):
        await self.sync.poll_once()
        self.selected = selection(2, "b" * 32)
        await self.sync.poll_once()
        self.assertEqual(len(list(self.sync.account_root.rglob("*.png"))), 3)
        self.assertFalse((self.sync.account_root / ("a" * 32)).exists())
        self.selected = {"selection_version": 3, "avatar": None}
        await self.sync.poll_once()
        self.assertEqual(list(self.sync.account_root.rglob("*.png")), [])

    async def test_prune_failure_never_rolls_back_complete_new_selection(self):
        await self.sync.poll_once()
        self.selected = selection(2, "b" * 32)
        with patch("avatar_client.shutil.rmtree", side_effect=OSError("busy")):
            await self.sync.poll_once()
        self.assertEqual(self.ui.state["avatar"]["avatar_id"], "b" * 32)
        self.assertEqual(self.ui.state["avatar_status"], "ready")
        self.assertEqual(json.loads((self.sync.account_root / "selection.json").read_bytes())["selection"]["selection_version"], 2)

    async def test_tampered_cache_image_rejected(self):
        await self.sync.poll_once()
        path = next(self.sync.account_root.rglob("idle.png"))
        data = bytearray(path.read_bytes()); data[-1] ^= 1; path.write_bytes(data)
        again = self.make_sync()
        await again.load_cache()
        self.assertIsNone(self.ui.state["avatar"])
        self.assertEqual(self.ui.state["avatar_status"], "error")

    async def test_server_user_scopes_and_manifest_identity_isolation(self):
        await self.sync.poll_once()
        original = self.sync.scope
        for kwargs in ({"user": "other-user"}, {"base": "https://other.invalid"}):
            other = self.make_sync(**kwargs)
            await other.load_cache()
            self.assertNotEqual(original, other.scope)
            self.assertIsNone(self.ui.state["avatar"])
            self.assertEqual(self.ui._avatar_assets, {})
        again = self.make_sync()
        manifest = again.account_root / "selection.json"
        data = json.loads(manifest.read_bytes()); data["scope"] = "0" * 64
        manifest.write_text(json.dumps(data))
        await again.load_cache()
        self.assertIsNone(self.ui.state["avatar"])

    async def test_old_inflight_response_cannot_restore_other_account(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def delayed(request):
            if request.url.path.endswith("current"):
                started.set(); await release.wait()
            return self.handle(request)
        old = self.make_sync(handler=delayed)
        task = asyncio.create_task(old.poll_once())
        await started.wait()
        new = self.make_sync(user="other-user")
        release.set()
        await task
        self.assertEqual(self.ui.state["avatar_scope"], new.scope)
        self.assertIsNone(self.ui.state["avatar"])
        self.assertEqual(self.ui._avatar_assets, {})

    async def test_redirect_and_unauthorized_never_follow_or_leak_key(self):
        for status in (302, 401):
            self.requests.clear()
            self.failure = lambda _: httpx.Response(status, headers={"location": "https://external.invalid/private"})
            await self.sync.poll_once()
            self.assertEqual(len(self.requests), 1)
            self.assertIsNone(self.ui.state["avatar"])
            self.assertNotIn("mock-private-key", self.ui.state["avatar_notice"])

    async def test_invalid_hash_dimensions_length_or_response_identity_rejected(self):
        for kind in ("hash", "dimensions", "bytes", "identity", "revision", "version", "frames"):
            self.selected = selection()
            if kind == "hash": self.selected["avatar"]["frames"]["idle"]["sha256"] = "0" * 64
            if kind == "dimensions": self.selected["avatar"]["frames"]["idle"]["width"] = 769
            if kind == "bytes": self.selected["avatar"]["frames"]["idle"]["bytes"] = MAX_IMAGE_BYTES + 1
            if kind == "identity": self.selected["user_id"] = "other-user"
            if kind == "revision": self.selected["avatar"]["revision"] = True
            if kind == "version": self.selected["selection_version"] = True
            if kind == "frames": del self.selected["avatar"]["frames"]["talk_2"]
            await self.sync.poll_once()
            self.assertIsNone(self.ui.state["avatar"], kind)

    async def test_hash_valid_but_invalid_png_rejected(self):
        for body in (b"not a png", png(width=767)):
            self.body = body; self.selected = selection(data=body)
            await self.sync.poll_once()
            self.assertIsNone(self.ui.state["avatar"])

    async def test_oversized_stream_rejected_without_cache(self):
        self.failure = lambda request: httpx.Response(200, content=b"x" * (MAX_IMAGE_BYTES + 1)) if request.url.path.endswith(".png") else None
        await self.sync.poll_once()
        self.assertIsNone(self.ui.state["avatar"])
        self.assertFalse((self.sync.account_root / "selection.json").exists())

    async def test_stale_or_same_version_changed_selection_rejected(self):
        await self.sync.poll_once()
        for value in (selection(0), selection(1, "b" * 32)):
            self.selected = value
            await self.sync.poll_once()
            self.assertEqual(self.ui.state["avatar"]["avatar_id"], "a" * 32)
            self.assertEqual(self.ui.state["avatar_selection_version"], 1)

    async def test_bridge_only_serves_registered_exact_urls(self):
        await self.sync.poll_once()
        class Connection:
            def respond(self, status, text):
                return Response(status, "", Headers(), text.encode())
        def get(path, **headers):
            return self.ui._http_request(Connection(), Request(path, Headers({"Host": "127.0.0.1:8766", **headers})))
        url = self.ui.state["avatar"]["frames"]["idle"]
        response = get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.body, self.body)
        self.assertEqual(response.headers["Content-Type"], "image/png")
        self.assertEqual(get(url, **{"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        for bad in (url.split("?")[0], url.replace(self.sync.scope, "0" * 64), "/avatar/../../.env"):
            self.assertEqual(get(bad).status_code, 404)
        self.ui.set_avatar_assets(self.sync.scope, {})
        self.assertEqual(get(url).status_code, 404)

    async def test_background_close_cancels_pending_request(self):
        started = asyncio.Event()
        async def waiting(request):
            started.set(); await asyncio.Event().wait()
        sync = self.make_sync(handler=waiting)
        sync.start()
        await started.wait()
        await asyncio.wait_for(sync.close(), 1)
        self.assertIsNone(sync._task)
        self.assertIsNone(self.ui.state["avatar"])


if __name__ == "__main__":
    unittest.main()
