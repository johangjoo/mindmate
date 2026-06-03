"""사용자 입력 주제에 따른 에이전트 모드 감지 테스트."""

from __future__ import annotations

import unittest

from mindmate.agent_mode_router import detect_agent_mode, normalize_agent_mode


class AgentModeRouterTest(unittest.TestCase):
    def test_cooking_topic_switches_to_chef(self) -> None:
        self.assertEqual(detect_agent_mode("나 된장찌개 끓여야해", "study"), "chef")

    def test_study_topic_switches_to_study(self) -> None:
        self.assertEqual(detect_agent_mode("미적분 문제 풀이 도와줘", "chef"), "study")

    def test_meta_question_keeps_current_mode(self) -> None:
        self.assertEqual(detect_agent_mode("너 지금 무슨 도우미야?", "chef"), "chef")
        self.assertEqual(detect_agent_mode("너 지금 무슨 도우미야?", "study"), "study")

    def test_unknown_text_keeps_current_mode(self) -> None:
        self.assertEqual(detect_agent_mode("오늘 좀 피곤하다", "chef"), "chef")

    def test_normalize_unknown_defaults_to_study(self) -> None:
        self.assertEqual(normalize_agent_mode("unknown"), "study")

    def test_normalize_aliases_to_supported_modes(self) -> None:
        self.assertEqual(normalize_agent_mode("요리사"), "chef")
        self.assertEqual(normalize_agent_mode("tutor"), "study")

    def test_clear_cooking_topic_switches_even_with_mode_word(self) -> None:
        self.assertEqual(detect_agent_mode("요리 모드로 된장찌개 도와줘", "study"), "chef")


if __name__ == "__main__":
    unittest.main()
