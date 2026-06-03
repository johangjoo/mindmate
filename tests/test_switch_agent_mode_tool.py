"""switch_agent_mode 로컬 도구 테스트."""

from __future__ import annotations

import unittest

from mindmate import local_tools


class SwitchAgentModeToolTest(unittest.TestCase):
    def test_switch_agent_mode_returns_restart_action(self) -> None:
        """모델이 요청한 모드를 메인 루프가 이해할 수 있는 action으로 돌려준다."""
        result = local_tools.execute(
            "switch_agent_mode",
            {"mode": "chef", "reason": "사용자가 된장찌개를 끓이려 한다."},
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "switch_agent_mode")
        self.assertEqual(result["mode"], "chef")
        self.assertIn("Realtime", result["message"])

    def test_switch_agent_mode_normalizes_alias(self) -> None:
        """도구 인자에 별칭이 들어와도 안전한 내부 모드로 정리한다."""
        result = local_tools.execute("switch_agent_mode", {"mode": "요리사"})

        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "chef")


if __name__ == "__main__":
    unittest.main()
