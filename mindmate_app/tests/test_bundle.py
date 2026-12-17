import hashlib
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from mindmate_app import build_portable as bundle


class BundleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "output" / "build.zip"
        # Exercise the real shared runtime. No local credentials or user assets
        # are copied, even into this temporary fixture.
        for name in bundle.FILES:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes((bundle.ROOT / name).read_bytes())

    def test_only_reviewed_runtime_is_archived(self):
        for name in (".env", "mindmate_app/.env", "mindmate_app/web/backup.js",
                     "src/local.py", "settings/assistant_profile.pi.local.json",
                     "outputs/a/session.json", "gesture/models/hand_landmarker.task"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"private-fixture")
        digest = bundle.build(self.root, self.output)
        self.assertEqual(digest, hashlib.sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(digest, bundle.build(self.root, self.output))
        with zipfile.ZipFile(self.output) as archive:
            self.assertIsNone(archive.testzip())
            files = archive.namelist()
            self.assertEqual(len(files), len(set(files)))
            self.assertEqual(set(files), {
                "MindMateProduct/" + name for name in (*bundle.FILES, "Start.cmd", "Setup.cmd")
            })
            self.assertIn("MindMateProduct/src/console_session.py", files)
            self.assertIn("MindMateProduct/mindmate_app/web/index.html", files)
            self.assertIn("MindMateProduct/gesture/worker.py", files)
            self.assertIn(b"%~dp0mindmate_app\\Start.cmd", archive.read("MindMateProduct/Start.cmd"))
            self.assertNotIn(b"private-fixture", b"".join(archive.read(n) for n in files))

    def test_prompt_contains_no_owner_override_and_keeps_demo_behavior(self):
        prompt = self.root / "src/session_prompt.py"
        original = prompt.read_bytes()
        bundle.build(self.root, self.output)
        with zipfile.ZipFile(self.output) as archive:
            packaged = archive.read("MindMateProduct/src/session_prompt.py")
        self.assertEqual(prompt.read_bytes(), original)
        self.assertNotIn(b"_OWNER_PRESENTATION_INSTRUCTIONS", packaged)
        self.assertNotIn(b"fixture_user", packaged)
        before, after = {}, {}
        exec(original, before)
        exec(packaged, after)
        for context in (None, {"text": "sample", "user": {"user_id": "demo_account"}}):
            self.assertEqual(before["build_instructions"](context), after["build_instructions"](context))

    def test_camera_uses_the_laptop_weights_and_retains_hash_checks(self):
        bundle.build(self.root, self.output)
        with zipfile.ZipFile(self.output) as archive:
            packaged = archive.read("MindMateProduct/gesture/scene_presence.py")
        laptop = self.root / "laptop"
        packaged_root = laptop / "MindMateProduct"
        file = packaged_root / "gesture/scene_presence.py"
        before = {"__file__": str(file)}
        exec((self.root / "gesture/scene_presence.py").read_bytes(), before)
        for host, expected in [("", packaged_root), (str(laptop), laptop)]:
            with patch.dict(os.environ, MINDMATE_HOST_ROOT=host):
                after = {"__file__": str(file)}
                exec(packaged, after)
                self.assertEqual(before["MODEL_SHA"], after["MODEL_SHA"])
                self.assertEqual(after["PersonCounter"].__init__.__defaults__,
                                 (expected / "gesture/models",))

    def test_partial_input_preserves_previous_good_archive(self):
        bundle.build(self.root, self.output)
        existing = self.output.read_bytes()
        (self.root / "mindmate_app/web/index.html").unlink()
        with self.assertRaises(FileNotFoundError):
            bundle.build(self.root, self.output)
        self.assertEqual(existing, self.output.read_bytes())

    def test_isolated_extraction_resolves_the_bundled_modules(self):
        bundle.build(self.root, self.output, check_imports=True)
        self.assertTrue(self.output.exists())

    def test_changed_profile_is_not_published(self):
        (self.root / bundle.PROFILE).write_text('{"account":"local"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "profile"):
            bundle.build(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_embedded_key_rejects_the_build_without_echoing_the_key(self):
        token = "sk-" + "Z" * 30
        (self.root / "mindmate_app/web/app.js").write_text(token, encoding="utf-8")
        with self.assertRaises(ValueError) as error:
            bundle.build(self.root, self.output)
        self.assertNotIn(token, str(error.exception))
        self.assertFalse(self.output.exists())
