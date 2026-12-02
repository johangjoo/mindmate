import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("voice_compare", ROOT / "tools/compare_voice.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class VoiceComparisonTests(unittest.TestCase):
    def test_both_modes_keep_memory_identity_and_do_not_edit_parent_environment(self):
        settings = {
            "MINDMATE_SERVER_URL": "https://existing.example",
            "MINDMATE_USER_ID": "existing-user", "MINDMATE_API_KEY": "test-only-key",
            "MINDMATE_CHARACTER_ID": "cooking", "OPENAI_REALTIME_MODEL": "existing-model",
            "MINDMATE_OUTPUT_MODE": "cosyvoice_tts", "MINDMATE_PROFILE": "pi",
        }
        with patch.dict(os.environ, settings, clear=True):
            for mode in launcher.MODES.values():
                env = launcher.comparison_environment(mode)
                self.assertEqual(env["MINDMATE_OUTPUT_MODE"], mode)
                self.assertEqual(env["MINDMATE_PROFILE"], "pc")
                for key in settings.keys() - {"MINDMATE_OUTPUT_MODE", "MINDMATE_PROFILE"}:
                    self.assertEqual(env[key], settings[key])
            self.assertEqual(dict(os.environ), settings)

    def test_database_failure_prevents_starting_a_memoryless_comparison(self):
        with patch.object(launcher, "check_devices", return_value=True), \
             patch.object(launcher, "check_memory", return_value=False), \
             patch.object(launcher.subprocess, "Popen") as process:
            self.assertFalse(launcher.run_mode("realtime_audio", SimpleNamespace()))
            process.assert_not_called()

    def test_realtime_path_does_not_require_cosyvoice(self):
        process = SimpleNamespace(wait=lambda: None, returncode=0)
        with patch.object(launcher, "check_devices", return_value=True), \
             patch.object(launcher, "check_memory", return_value=True), \
             patch.object(launcher, "port_is_open", return_value=False), \
             patch.object(launcher, "ensure_tts") as tts, \
             patch.object(launcher.subprocess, "Popen", return_value=process):
            self.assertTrue(launcher.run_mode("realtime_audio", SimpleNamespace()))
            tts.assert_not_called()

    def test_ready_cosyvoice_is_reused_without_starting_a_duplicate(self):
        with patch.object(launcher, "tts_ready", return_value=True), \
             patch.object(launcher.subprocess, "Popen") as process:
            self.assertTrue(launcher.ensure_tts(SimpleNamespace(tts_server_url="http://127.0.0.1:8765"), start=True))
            process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
