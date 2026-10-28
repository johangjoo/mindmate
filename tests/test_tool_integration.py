"""도구 분리 후 기존 실행 모드와 이벤트 등록 계약을 검증한다."""

from __future__ import annotations

import inspect
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from mindmate import local_tools, session_config


class ToolIntegrationTest(unittest.TestCase):
    def test_every_published_tool_has_matching_callable_arguments(self) -> None:
        definitions = local_tools.TOOL_DEFINITIONS
        names = [item["name"] for item in definitions]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("switch_agent_mode", names)
        self.assertIn("end_session", names)
        for definition in definitions:
            name = definition["name"]
            with self.subTest(name=name):
                function = getattr(local_tools, name)
                self.assertIs(local_tools._registry[name], function)
                self.assertLessEqual(set(definition["parameters"]["properties"]), set(inspect.signature(function).parameters))

    def test_session_modes_keep_default_alias_and_unknown_behavior(self) -> None:
        for default in ("chef", "study", "cook", "unknown"):
            for value, expected in (("cooking", "chef"), ("요리사", "chef"), ("tutor", "study"), ("학습", "study"), ("invalid", "study"), ("   ", "study")):
                with self.subTest(default=default, value=value), patch.object(session_config, "AGENT_MODE", default):
                    self.assertEqual(session_config._normalize_agent_mode(value), expected)
            with patch.object(session_config, "AGENT_MODE", default):
                expected = "chef" if default in {"chef", "cook"} else "study"
                self.assertEqual(session_config._normalize_agent_mode(None), expected)
                self.assertEqual(session_config._normalize_agent_mode(""), expected)

    def test_direct_and_package_imports_register_handlers_and_tools(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for prefix in ("", "mindmate."):
            with self.subTest(prefix=prefix):
                script = f'''
import importlib
import json
from unittest.mock import patch
with patch("socket.socket.connect", side_effect=AssertionError("외부 연결 금지")):
    importlib.import_module("{prefix}main")
    handlers = importlib.import_module("{prefix}handlers")
    importlib.reload(handlers)
    router = importlib.import_module("{prefix}event_router").router
    state = importlib.import_module("{prefix}state").session_state
    tools = importlib.import_module("{prefix}local_tools")
    assert all(len(items) == len(set(items)) for items in router._handlers.values())
    assert len(router._handlers["response.created"]) == 1
    router.route({{"type": "response.created"}})
    assert state.is_responding
    assert tools.execute("switch_agent_mode", {{"mode": "cook", "score": 9}})["ok"]
    print(json.dumps([item["name"] for item in tools.TOOL_DEFINITIONS]))
'''
                result = subprocess.run(
                    [sys.executable, "-B", "-c", script], cwd=root,
                    env=dict(os.environ, PYTHONPATH=str(root.parent), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8"),
                    capture_output=True, text=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('"get_daily_weather"', result.stdout)


if __name__ == "__main__":
    unittest.main()
