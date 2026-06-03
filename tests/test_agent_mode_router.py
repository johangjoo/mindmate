"""에이전트 모드 이름 정규화 테스트."""

from __future__ import annotations

import unittest

from mindmate.agent_mode_router import normalize_agent_mode


class AgentModeRouterTest(unittest.TestCase):
    def test_supported_modes_are_returned_unchanged(self) -> None:
        """내부 표준 모드 이름은 그대로 유지한다."""
        self.assertEqual(normalize_agent_mode("chef"), "chef")
        self.assertEqual(normalize_agent_mode("study"), "study")

    def test_aliases_are_normalized_to_supported_modes(self) -> None:
        """사용자가 넣을 수 있는 별칭을 내부 표준 모드로 바꾼다."""
        self.assertEqual(normalize_agent_mode("요리사"), "chef")
        self.assertEqual(normalize_agent_mode("cook"), "chef")
        self.assertEqual(normalize_agent_mode("학습도우미"), "study")
        self.assertEqual(normalize_agent_mode("tutor"), "study")

    def test_unknown_mode_defaults_to_study(self) -> None:
        """알 수 없는 값은 안전한 기본값인 study로 처리한다."""
        self.assertEqual(normalize_agent_mode("unknown"), "study")
        self.assertEqual(normalize_agent_mode(None), "study")


if __name__ == "__main__":
    unittest.main()
