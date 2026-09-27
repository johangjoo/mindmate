"""모델 준비는 네트워크와 추론 없이 임시 폴더에서 검증한다."""

import hashlib
import importlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))


class ModelSetupTests(unittest.TestCase):
    def setUp(self):
        try:
            self.setup = importlib.import_module("app.setup")
        except ModuleNotFoundError:
            self.fail("새 PC 모델 준비 기능이 없습니다")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = b"verified model fixture"
        self.manifest = {"model.task": ("https://example.invalid/model.task", hashlib.sha256(self.data).hexdigest())}

    def test_download_is_verified_and_published_without_partial_files(self):
        with patch.object(self.setup, "MODELS", self.manifest), \
             patch("app.setup.urlopen", return_value=io.BytesIO(self.data)):
            self.setup.prepare_models(self.root)
        self.assertEqual((self.root / "models/model.task").read_bytes(), self.data)
        self.assertEqual([p.name for p in (self.root / "models").iterdir()], ["model.task"])

    def test_existing_matching_model_is_preserved_offline(self):
        path = self.root / "models/model.task"
        path.parent.mkdir()
        path.write_bytes(self.data)
        with patch.object(self.setup, "MODELS", self.manifest), \
             patch("app.setup.urlopen", side_effect=AssertionError("must remain offline")):
            self.setup.prepare_models(self.root)
        self.assertEqual(path.read_bytes(), self.data)

    def test_invalid_download_never_replaces_existing_model(self):
        path = self.root / "models/model.task"
        path.parent.mkdir()
        path.write_bytes(b"custom existing model")
        with patch.object(self.setup, "MODELS", self.manifest), \
             patch("app.setup.urlopen", return_value=io.BytesIO(b"invalid")), \
             self.assertRaises(ValueError):
            self.setup.prepare_models(self.root)
        self.assertEqual(path.read_bytes(), b"custom existing model")
        self.assertEqual(len(list(path.parent.iterdir())), 1)

    def test_corrupt_download_is_not_installed(self):
        with patch.object(self.setup, "MODELS", self.manifest), \
             patch("app.setup.urlopen", return_value=io.BytesIO(b"invalid")), \
             self.assertRaises(ValueError):
            self.setup.prepare_models(self.root)
        self.assertEqual(list((self.root / "models").iterdir()), [])

    def test_network_failure_leaves_no_partial_model(self):
        with patch.object(self.setup, "MODELS", self.manifest), \
             patch("app.setup.urlopen", side_effect=OSError("offline")), \
             self.assertRaises(OSError):
            self.setup.prepare_models(self.root)
        self.assertEqual(list((self.root / "models").iterdir()), [])
