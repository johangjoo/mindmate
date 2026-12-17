"""Read-only Pi avatar sync. Authenticated bytes never expose keys to the kiosk."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
import zlib
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx


FRAMES = ("idle", "talk_1", "talk_2")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_BYTES = 32 * 1024
HEX_ID = re.compile(r"[0-9a-f]{32}\Z")
HEX_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**53 - 1


def _selection(raw):
    if not isinstance(raw, dict) or not _integer(raw.get("selection_version")):
        raise ValueError("Invalid selection version")
    if "avatar" not in raw:
        raise ValueError("Missing selection")
    result = {"selection_version": raw["selection_version"], "avatar": None}
    avatar = raw["avatar"]
    if avatar is None:
        return result
    if (not isinstance(avatar, dict) or avatar.get("status") != "ready"
            or not isinstance(avatar.get("avatar_id"), str)
            or not HEX_ID.fullmatch(avatar["avatar_id"])
            or not _integer(avatar.get("revision"), 1)):
        raise ValueError("Avatar is not ready")
    frames = avatar.get("frames")
    if not isinstance(frames, dict) or set(frames) != set(FRAMES):
        raise ValueError("Invalid frames")
    checked = {}
    for name in FRAMES:
        frame = frames[name]
        if (not isinstance(frame, dict) or not isinstance(frame.get("sha256"), str)
                or not HEX_SHA.fullmatch(frame["sha256"])
                or not _integer(frame.get("bytes"), 1) or frame["bytes"] > MAX_IMAGE_BYTES
                or type(frame.get("width")) is not int or frame["width"] != 768
                or type(frame.get("height")) is not int or frame["height"] != 768):
            raise ValueError("Invalid frame metadata")
        # Never follow server-provided asset URLs or persist them in the cache.
        checked[name] = {key: frame[key] for key in ("sha256", "bytes", "width", "height")}
    result["avatar"] = {"avatar_id": avatar["avatar_id"], "revision": avatar["revision"],
                        "status": "ready", "frames": checked}
    return result


def _validate_png(data, metadata):
    if (len(data) != metadata["bytes"] or len(data) > MAX_IMAGE_BYTES
            or hashlib.sha256(data).hexdigest() != metadata["sha256"]):
        raise ValueError("Image size/hash mismatch")
    if (len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n"
            or data[8:16] != b"\0\0\0\rIHDR"
            or struct.unpack(">II", data[16:24]) != (768, 768)
            or zlib.crc32(data[12:29]) & 0xffffffff != struct.unpack(">I", data[29:33])[0]):
        raise ValueError("Invalid PNG header")


def _bundle_hash(avatar):
    return hashlib.sha256(json.dumps(avatar, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AvatarSync:
    """One immutable server/account identity, cancellable background polling."""

    def __init__(self, base_url, user_id, api_key, ui, *, cache_root=None,
                 client=None, poll_seconds=30):
        parsed = urlsplit(base_url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not isinstance(user_id, str) or not user_id or len(user_id) > 256
                or user_id in {".", ".."} or any(ord(char) < 32 for char in user_id)
                or not api_key):
            raise ValueError("Avatar account configuration unavailable")
        self.base_url = base_url.rstrip("/")
        self.user_id = user_id
        self.api_key = api_key
        self.api_path = "/users/" + quote(user_id, safe="") + "/avatars"
        self.scope = hashlib.sha256((self.base_url + "\n" + user_id).encode()).hexdigest()
        root = cache_root or os.getenv("MINDMATE_AVATAR_CACHE_DIR") or Path.home() / ".local/state/MindMate/avatar"
        self.root = Path(root).expanduser().resolve()
        self.account_root = self.root / self.scope
        self.ui = ui
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=False,
                                                 trust_env=False)
        self._owns_client = client is None
        self.poll_seconds = max(1, poll_seconds)
        self._task = None
        self._closed = False
        self._selection = None
        self.ui.set_avatar_assets(self.scope, {})
        self.ui.update(avatar_scope=self.scope, avatar=None, avatar_selection_version=None,
                       avatar_status="loading", avatar_notice="")

    @classmethod
    def from_config(cls, config, ui, **kwargs):
        return cls(config.memory_server_url, config.memory_user_id, config.memory_api_key, ui, **kwargs)

    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self.run())

    async def close(self):
        self._closed = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._owns_client:
            await self.client.aclose()

    def _safe_path(self, *parts):
        path = self.root
        for part in (self.scope, *parts):
            path = path / part
            if path.is_symlink():
                raise ValueError("Symlink in avatar cache")
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Invalid cache path")
        return path

    def _mkdir(self, path):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.chmod(0o700)

    def _write_atomic(self, path, data):
        self._mkdir(path.parent)
        fd, temporary = tempfile.mkstemp(prefix=".avatar-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                os.chmod(temporary, 0o600)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _read_cache(self):
        manifest = self._safe_path("selection.json")
        if not manifest.exists():
            return None
        if manifest.stat().st_size > MAX_MANIFEST_BYTES:
            raise ValueError("Oversized cache manifest")
        cached = json.loads(manifest.read_bytes())
        if not isinstance(cached, dict) or cached.get("scope") != self.scope:
            raise ValueError("Cache identity mismatch")
        selection = _selection(cached.get("selection"))
        images = {}
        if avatar := selection["avatar"]:
            for name in FRAMES:
                path = self._safe_path(avatar["avatar_id"], _bundle_hash(avatar), name + ".png")
                if path.stat().st_size != avatar["frames"][name]["bytes"]:
                    raise ValueError("Cached image size mismatch")
                images[name] = path.read_bytes()
                _validate_png(images[name], avatar["frames"][name])
        return selection, images

    def _write_cache(self, selection, images):
        self._mkdir(self._safe_path())
        if avatar := selection["avatar"]:
            for name in FRAMES:
                self._write_atomic(self._safe_path(avatar["avatar_id"], _bundle_hash(avatar), name + ".png"), images[name])
        payload = json.dumps({"scope": self.scope, "selection": selection}, separators=(",", ":")).encode()
        self._write_atomic(self._safe_path("selection.json"), payload)

    def _prune_cache(self, selection):
        """After committing the pointer, retain only the current bundle here."""
        avatar = selection["avatar"]
        keep = (avatar["avatar_id"], _bundle_hash(avatar)) if avatar else None
        account = self._safe_path()
        for folder in account.iterdir():
            if not HEX_ID.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                continue
            for bundle in folder.iterdir():
                if (not HEX_SHA.fullmatch(bundle.name) or bundle.is_symlink() or not bundle.is_dir()
                        or not bundle.resolve().is_relative_to(account.resolve())):
                    continue
                if keep != (folder.name, bundle.name):
                    shutil.rmtree(bundle)
            if not any(folder.iterdir()):
                folder.rmdir()

    async def _prune_after_commit(self, selected):
        try:
            await asyncio.to_thread(self._prune_cache, selected)
        except (OSError, ValueError):
            # A cleanup failure must not roll back the new complete selection.
            pass

    def _publish(self, selection, images):
        if self._closed or self.ui.state.get("avatar_scope") != self.scope:
            return
        avatar = selection["avatar"]
        descriptor = None
        assets = {}
        if avatar is not None:
            urls = {}
            for name in FRAMES:
                url = f"/avatar/{self.scope}/{avatar['avatar_id']}/{name}.png?v={_bundle_hash(avatar)}"
                urls[name] = url
                assets[url] = images[name]
            descriptor = {"avatar_id": avatar["avatar_id"], "revision": avatar["revision"], "frames": urls}
        self.ui.set_avatar_assets(self.scope, assets)
        self._selection = selection
        self.ui.update(avatar_scope=self.scope, avatar=descriptor,
                       avatar_selection_version=selection["selection_version"],
                       avatar_status="ready" if avatar else "default", avatar_notice="")

    async def load_cache(self):
        try:
            cached = await asyncio.to_thread(self._read_cache)
            if cached is not None:
                self._publish(*cached)
        except (OSError, ValueError, TypeError, KeyError):
            if self.ui.state.get("avatar_scope") == self.scope:
                self.ui.update(avatar_status="error", avatar_notice="캐릭터 캐시 확인 실패 · 기본 화면 사용")

    async def _get_bytes(self, path, limit):
        # Explicit fixed paths, no redirects, and bounded streaming prevent both
        # credential redirection and unbounded image/JSON response buffering.
        async with self.client.stream("GET", self.base_url + path,
                                      headers={"X-API-Key": self.api_key, "User-Agent": "MindMate-Pi-Avatar/1"},
                                      follow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError("Avatar request unavailable")
            size = response.headers.get("content-length")
            if size is not None and (not size.isdigit() or int(size) > limit):
                raise ValueError("Oversized avatar response")
            chunks, total = [], 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > limit:
                    raise ValueError("Oversized avatar response")
                chunks.append(chunk)
            return b"".join(chunks)

    async def poll_once(self):
        if self._closed or self.ui.state.get("avatar_scope") != self.scope:
            return
        try:
            raw = json.loads(await self._get_bytes(self.api_path + "/current", MAX_MANIFEST_BYTES))
            if isinstance(raw, dict) and "user_id" in raw and raw["user_id"] != self.user_id:
                raise ValueError("Response identity mismatch")
            selected = _selection(raw)
            if self._selection is not None:
                old_version = self._selection["selection_version"]
                if selected["selection_version"] < old_version:
                    raise ValueError("Stale avatar selection")
                if selected["selection_version"] == old_version:
                    if selected != self._selection:
                        raise ValueError("Inconsistent avatar selection")
                    if not self._closed and self.ui.state.get("avatar_scope") == self.scope:
                        self.ui.update(avatar_status="ready" if selected["avatar"] else "default", avatar_notice="")
                    return
            images = {}
            if avatar := selected["avatar"]:
                if self._closed or self.ui.state.get("avatar_scope") != self.scope:
                    return
                self.ui.update(avatar_status="loading", avatar_notice="캐릭터 다운로드 중")
                for name in FRAMES:
                    images[name] = await self._get_bytes(
                        self.api_path + "/" + avatar["avatar_id"] + "/assets/" + name + ".png", MAX_IMAGE_BYTES)
                    await asyncio.to_thread(_validate_png, images[name], avatar["frames"][name])
                await asyncio.to_thread(self._write_cache, selected, images)
                self._publish(selected, images)
                await self._prune_after_commit(selected)
            else:
                # A confirmed clear always wins over the last successful cache.
                self._publish(selected, {})
                try:
                    await asyncio.to_thread(self._write_cache, selected, {})
                    await self._prune_after_commit(selected)
                except OSError:
                    # Do not restore the removed avatar at the next startup.
                    await asyncio.to_thread(self._safe_path("selection.json").unlink, missing_ok=True)
                    raise
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            if not self._closed and self.ui.state.get("avatar_scope") == self.scope:
                self.ui.update(avatar_status="error", avatar_notice="캐릭터 동기화 실패 · 기존 화면 유지")

    async def run(self):
        await self.load_cache()
        while not self._closed:
            await self.poll_once()
            await asyncio.sleep(self.poll_seconds)
