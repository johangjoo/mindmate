from __future__ import annotations

import io
import asyncio
from contextlib import nullcontext
import importlib.util
import json
import os
import queue
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from dotenv import dotenv_values
from raspberry_pi.configure import configure, valid_remote_url
from src.config import resolve_assistant_profile_path
from wakeword.sherpa_detector import SherpaWakeWordDetector
def load_tool(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ready = load_tool("pi_preflight", "check_pi_ready.py")
download = load_tool("pi_download", "download_korean_model.py")
REQUIRED_FILES = download.REQUIRED_FILES
model_complete = download.model_complete
unpack_model = download.unpack_model


class PiDeploymentTests(unittest.TestCase):
    def test_idle_shutdown_releases_audio_queue_worker(self):
        detector = SherpaWakeWordDetector.__new__(SherpaWakeWordDetector)
        detector._queue = queue.Queue()
        detector._wake_phrases = ("test",)
        detector._input_device = None
        detector._recognizer = SimpleNamespace(create_stream=lambda: object())
        async def run():
            with patch("wakeword.sherpa_detector.sd.InputStream", return_value=nullcontext()):
                task = asyncio.create_task(detector.wait_for_wake_phrase())
                await asyncio.sleep(0.1)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            shutdown = asyncio.create_task(asyncio.get_running_loop().shutdown_default_executor())
            try:
                await asyncio.wait_for(asyncio.shield(shutdown), timeout=2)
            finally:
                # Release an old, indefinitely blocking implementation on failure.
                detector._queue.put(None)
                await shutdown
        asyncio.run(run())

    def test_existing_settings_survive_reconfigure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "settings").mkdir()
            (root / "settings/assistant_profile.pi.json").write_text('{"input_device":"USB"}')
            env = root / ".env"
            env.write_text("OPENAI_API_KEY='secret'\nMINDMATE_SERVER_URL='https://example.test'\n"
                           "MINDMATE_USER_ID='test'\nMINDMATE_API_KEY='other-secret'\n"
                           "MINDMATE_CHARACTER_ID='cooking'\nMINDMATE_OUTPUT_MODE='cosyvoice_tts'\n"
                           "MINDMATE_TTS_SERVER_URL='http://gpu.test:8765'\nCUSTOM='keep'\n")
            before = dotenv_values(env)
            configure(root, kiosk=True, interactive=False)
            profile = root / "settings/assistant_profile.pi.local.json"
            profile.write_text('{"input_device":"My mic"}')
            configure(root, kiosk=True, interactive=False)
            after = dotenv_values(env)
            for key, value in before.items():
                self.assertEqual(after[key], value)
            self.assertEqual(json.loads(profile.read_text())["input_device"], "My mic")
            self.assertEqual(after["MINDMATE_UI_ENABLED"], "true")

    def test_invalid_remote_url_and_missing_config_fail(self):
        for value in ("", "http://127.0.0.1:8000", "http://<server-ip>:8000", "http://user:secret@host", "file:///test"):
            self.assertFalse(valid_remote_url(value))
        self.assertTrue(valid_remote_url("http://127.0.0.1:18765", allow_loopback=True))
        self.assertFalse(valid_remote_url("http://user:secret@localhost:18765", allow_loopback=True))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                configure(Path(directory), kiosk=True, interactive=False)

    def test_local_pi_profile_does_not_change_pc(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory)
            for name in ("pi", "pc", "pi.local"):
                (settings / f"assistant_profile.{name}.json").write_text("{}")
            with patch("src.config.SETTINGS_DIR", settings), patch.dict(os.environ, {"MINDMATE_PROFILE": "pi"}):
                self.assertEqual(resolve_assistant_profile_path()[1].name, "assistant_profile.pi.local.json")
            with patch("src.config.SETTINGS_DIR", settings), patch.dict(os.environ, {"MINDMATE_PROFILE": "pc"}):
                self.assertEqual(resolve_assistant_profile_path()[1].name, "assistant_profile.pc.json")

    def test_network_check_only_authenticates_user_and_checks_tts(self):
        config = SimpleNamespace(memory_server_url="https://memory.test", memory_user_id="a b",
                                 memory_api_key="secret", output_mode="cosyvoice_tts", tts_server_url="http://gpu.test:8765")
        calls = []
        def opener(request, timeout):
            calls.append((request.get_method(), request.full_url))
            return io.BytesIO(b'{"status":"ready"}')
        with patch.object(ready, "urlopen", opener):
            self.assertTrue(ready.check_network(config))
        self.assertEqual(calls, [("GET", "https://memory.test/users/a%20b"), ("GET", "http://gpu.test:8765/health")])

    def test_incomplete_model_is_not_accepted_and_archive_cannot_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dest = root / "model"
            dest.mkdir()
            self.assertFalse(model_complete(dest))
            archive = root / "model.tar.bz2"
            with tarfile.open(archive, "w:bz2") as tar:
                entry = tarfile.TarInfo("../escaped")
                entry.size = 1
                tar.addfile(entry, io.BytesIO(b"x"))
            with self.assertRaises(ValueError):
                unpack_model(archive, dest)
            self.assertFalse((root / "escaped").exists())
            with tarfile.open(archive, "w:bz2") as tar:
                for name in REQUIRED_FILES:
                    entry = tarfile.TarInfo("model/" + name)
                    entry.size = 1
                    tar.addfile(entry, io.BytesIO(b"x"))
            unpack_model(archive, dest)
            self.assertTrue(model_complete(dest))


if __name__ == "__main__":
    unittest.main()
