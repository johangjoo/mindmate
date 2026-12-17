from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mindmate_app import configuration as configuration


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "MindMateProduct"
        self.host = Path(self.temp.name) / "host"
        self.private = Path(self.temp.name) / "private"
        (self.root / "mindmate_app").mkdir(parents=True)
        (self.root / "settings").mkdir()
        self.host.mkdir()
        profile_source = configuration.ROOT / "settings" / "assistant_profile.pi.json"
        (self.root / "settings" / "assistant_profile.pi.json").write_bytes(profile_source.read_bytes())
        root_patch = patch.object(configuration, "ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        env_patch = patch.dict(os.environ, {
            "LOCALAPPDATA": str(self.private),
            "MINDMATE_HOST_ROOT": str(self.host),
            "OPENAI_API_KEY": "test-openai-secret",
        }, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def connection(self, **changes):
        path = configuration.default_connection_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        values = {"user_id": "demo_account", "api_key": "test-exhibition-secret",
                  "server_url": "https://api.example.invalid"}
        values.update(changes)
        path.write_text(json.dumps(values), encoding="utf-8")
        return path

    def local_env(self, extra="", *, user="demo_account", key="test-dedicated-secret"):
        path = self.root / "mindmate_app" / ".env"
        path.write_text(f"MINDMATE_USER_ID={user}\nMINDMATE_API_KEY={key}\n" + extra,
                        encoding="utf-8")
        return path

    def test_private_profile_and_fixed_device_contract(self):
        self.connection()
        os.environ.update({"MINDMATE_USER_ID": "personal", "MINDMATE_API_KEY": "personal-secret",
                           "MINDMATE_TTS_SERVER_URL": "https://wrong.invalid/users/personal/inference/tts",
                           "OPENAI_REALTIME_MODEL": "other-model", "MINDMATE_PROFILE": "pc"})
        c = configuration.load_product_config()
        self.assertIsInstance(c, configuration.AppConfig)
        self.assertEqual(c.memory_user_id, "demo_account")
        self.assertEqual(c.memory_api_key, "test-exhibition-secret")
        self.assertEqual(c.model, "gpt-realtime-2.1")
        self.assertEqual(c.reasoning_effort, "medium")
        self.assertEqual(c.tts_model, "qwen-1.7b")
        self.assertEqual(c.profile_name, "pi")
        self.assertEqual(c.output_mode, "cosyvoice_tts")
        self.assertEqual(c.profile.awake_idle_seconds, 30)
        self.assertEqual(c.profile.wake_engine, "sherpa")
        self.assertEqual(c.profile.language, "ko")
        self.assertEqual((c.profile.input_device, c.profile.output_device), ("default", "default"))
        self.assertEqual(c.profile.wake_model_path, self.host / "models" / configuration.SHERPA_MODEL_DIRECTORY)
        self.assertEqual(c.tts_server_url, "https://api.example.invalid/users/demo_account/inference/tts")

    def test_reasoning_override_is_scoped_to_product_settings(self):
        self.connection()
        os.environ["OPENAI_REALTIME_REASONING_EFFORT"] = "low"
        self.assertEqual(configuration.load_product_config().reasoning_effort, "medium")
        for value in ("high", ""):
            with self.subTest(value=value):
                self.local_env(f"OPENAI_REALTIME_REASONING_EFFORT={value}\n")
                self.assertEqual(configuration.load_product_config().reasoning_effort, value)

    def test_missing_profile_never_uses_environment_or_host_personal_account(self):
        os.environ.update({"MINDMATE_USER_ID": "personal", "MINDMATE_API_KEY": "personal-secret"})
        (self.host / ".env").write_text("MINDMATE_USER_ID=personal\nMINDMATE_API_KEY=personal-secret\n")
        with self.assertRaises(configuration.ProductConfigError) as caught:
            configuration.load_product_config()
        self.assertNotIn("personal", str(caught.exception))

    def test_product_wake_prefers_174m_and_keeps_original_on_bad_assets(self):
        from mindmate_app.conversation import _ProductionBackend
        self.connection()
        models = self.host / "models"
        current = models / configuration.ZIPFORMER_174M
        original = models / configuration.SHERPA_MODEL_DIRECTORY
        current.mkdir(parents=True)
        original.mkdir()
        config = configuration.load_product_config()
        self.assertEqual(config.profile.wake_model_path, current)
        wake = _ProductionBackend().wake
        digests = {name: hashlib.sha256(name.encode()).hexdigest()
                   for name in configuration.WAKE_MODEL_FILES}
        with patch.object(configuration, "WAKE_MODEL_FILES", digests), \
                patch("wakeword.factory.create_wakeword_detector") as factory:
            factory.side_effect = lambda cfg, prefer_name: (cfg.profile.wake_model_path, prefer_name)
            self.assertEqual(wake(config), (original, True))
            for name in digests:
                (current / name).write_bytes(name.encode())
            self.assertEqual(wake(config), (current, True))
            (current / "tokens.txt").write_bytes(b"broken")
            self.assertEqual(wake(config), (original, True))
            self.assertEqual(config.profile.wake_model_path, current)

    def test_native_174m_load_failure_retries_old_model_once(self):
        from mindmate_app.conversation import _ProductionBackend
        self.connection()
        (self.host / "models" / configuration.ZIPFORMER_174M).mkdir(parents=True)
        config = configuration.load_product_config()
        with patch.object(configuration, "verified_wake_model", return_value=True), \
                patch("wakeword.factory.create_wakeword_detector",
                      side_effect=[RuntimeError("unavailable"), "legacy"]) as factory:
            self.assertEqual(_ProductionBackend().wake(config), "legacy")
            self.assertEqual([call.args[0].profile.wake_model_path.name for call in factory.call_args_list],
                             [configuration.ZIPFORMER_174M, configuration.SHERPA_MODEL_DIRECTORY])

    def test_wrong_account_fails_even_when_private_profile_is_valid(self):
        self.connection()
        self.local_env(user="personal")
        with self.assertRaisesRegex(configuration.ProductConfigError, "전시 계정"):
            configuration.load_product_config()

    def test_incomplete_selected_env_does_not_fall_back(self):
        self.connection()
        self.local_env(key="")
        with self.assertRaisesRegex(configuration.ProductConfigError, "연결 키"):
            configuration.load_product_config()

    def test_explicit_missing_file_does_not_fall_back(self):
        self.connection()
        self.local_env()
        os.environ["MINDMATE_APP_ENV_FILE"] = str(self.root / "missing.env")
        with self.assertRaises(configuration.ProductConfigError):
            configuration.load_product_config()

    def test_explicit_env_has_priority_and_supports_local_audio(self):
        self.connection()
        self.local_env()
        env = self.root / "explicit.env"
        env.write_text("MINDMATE_USER_ID=demo_account\nMINDMATE_API_KEY=explicit-secret\n"
                       "OPENAI_API_KEY=dedicated-openai\nMINDMATE_INPUT_DEVICE=USB Mic\n"
                       "MINDMATE_OUTPUT_DEVICE=USB Speaker\n", encoding="utf-8")
        os.environ["MINDMATE_APP_ENV_FILE"] = str(env)
        c = configuration.load_product_config()
        self.assertEqual(c.memory_api_key, "explicit-secret")
        self.assertEqual(c.api_key, "dedicated-openai")
        self.assertEqual((c.profile.input_device, c.profile.output_device), ("USB Mic", "USB Speaker"))

    def test_explicit_json_and_json_account_validation(self):
        self.connection()
        other = self.root / "explicit.json"
        other.write_text(json.dumps({"user_id": "demo_account", "api_key": "other-secret"}))
        os.environ["MINDMATE_APP_CONNECTION_FILE"] = str(other)
        self.assertEqual(configuration.load_product_config().memory_api_key, "other-secret")
        other.write_text(json.dumps({"user_id": "personal", "api_key": "other-secret"}))
        with self.assertRaises(configuration.ProductConfigError):
            configuration.load_product_config()

    def test_common_host_file_only_supplies_openai_key_and_is_not_modified(self):
        self.connection()
        del os.environ["OPENAI_API_KEY"]
        host_env = self.host / ".env"
        original = ("OPENAI_API_KEY=host-openai\nMINDMATE_USER_ID=personal\n"
                    "MINDMATE_API_KEY=host-personal\nMINDMATE_SERVER_URL=https://wrong.invalid\n")
        host_env.write_text(original, encoding="utf-8")
        before = dict(os.environ)
        c = configuration.load_product_config()
        self.assertEqual(c.api_key, "host-openai")
        self.assertEqual(c.memory_api_key, "test-exhibition-secret")
        self.assertEqual(c.memory_server_url, configuration.DEFAULT_SERVER_URL)
        self.assertEqual(host_env.read_text(encoding="utf-8"), original)
        self.assertEqual(dict(os.environ), before)

    def test_missing_openai_is_safe(self):
        self.connection()
        del os.environ["OPENAI_API_KEY"]
        with self.assertRaisesRegex(configuration.ProductConfigError, "대화 API"):
            configuration.load_product_config()

    def test_bad_json_and_parser_errors_are_safe(self):
        p = self.connection()
        p.write_text('{"api_key":"test-never-log-this"', encoding="utf-8")
        with self.assertRaises(configuration.ProductConfigError) as caught:
            configuration.load_product_config()
        self.assertNotIn("test-never-log-this", str(caught.exception))
        self.assertNotIn(str(p), str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)
        self.local_env('BROKEN="test-never-log-this\n')
        with self.assertRaises(configuration.ProductConfigError) as caught:
            configuration.load_product_config()
        self.assertNotIn("test-never-log-this", str(caught.exception))

    def test_env_interpolation_cannot_borrow_personal_credentials(self):
        os.environ["PERSONAL_KEY"] = "personal-secret"
        self.local_env(key="${PERSONAL_KEY}")
        with self.assertRaises(configuration.ProductConfigError):
            configuration.load_product_config()

    def test_invalid_header_keys_are_rejected_without_echo(self):
        for key in ["private key", "private\nkey", "private\tkey", "키-value", "private\x7fkey"]:
            with self.subTest(kind="invalid key"):
                self.connection(api_key=key)
                with self.assertRaises(configuration.ProductConfigError) as caught:
                    configuration.load_product_config()
                self.assertNotIn(key, str(caught.exception))

    def test_unsafe_server_addresses_are_rejected_without_echo(self):
        for url in ["http://api.example.invalid", "https://user:private-key@api.example.invalid",
                    "https://api.example.invalid?key=private-key", "https://api.example.invalid/users/personal",
                    "https://api.example.invalid/#private-key", "https://api.example.invalid:bad",
                    "https://api.example.invalid:8080", "https://api.example.invalid\\evil.invalid"]:
            with self.subTest(url=url):
                self.connection(server_url=url)
                with self.assertRaises(configuration.ProductConfigError) as caught:
                    configuration.load_product_config()
                self.assertNotIn(url, str(caught.exception))
                self.assertNotIn("private-key", str(caught.exception))

    def test_repr_and_replace_do_not_expose_keys(self):
        self.connection()
        c = replace(configuration.load_product_config(), memory_character_id="shared")
        self.assertNotIn(c.api_key, repr(c))
        self.assertNotIn(c.memory_api_key, str(c))
        self.assertIsInstance(c, configuration.AppConfig)

    def test_import_keeps_personal_env_out_and_src_import_first(self):
        # A separate interpreter verifies startup itself, before config was
        # already imported by another test. No network/model/hardware use.
        project = Path(__file__).resolve().parents[2]
        code = (
            "import os,sys; before=dict(os.environ); "
            "import mindmate_app.configuration as c; "
            "assert dict(os.environ)==before; "
            "assert sys.path[0]==str(c.ROOT/'src'); "
            "assert sys.path[1]==str(c.ROOT); "
            "assert c._config_module.__name__=='config'"
        )
        result = subprocess.run([sys.executable, "-c", code], cwd=project, env=dict(os.environ),
                                capture_output=True, text=True, timeout=15)
        # Never include a child environment or stderr in assertion output.
        self.assertEqual(result.returncode, 0, "설정 가져오기 격리 검사 실패")


if __name__ == "__main__":
    unittest.main()
