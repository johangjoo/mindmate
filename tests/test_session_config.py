"""세션 지시문 에이전트 스위칭을 검증하는 테스트."""

from __future__ import annotations

import unittest

from mindmate import session_config


class SessionConfigTest(unittest.TestCase):
    """캐릭터별 세션 payload가 의도대로 만들어지는지 확인한다."""

    def _build_instructions(self, agent_mode: str, specialized_content: str) -> str:
        payload = session_config.build_session_update(
            user_profile={},
            memory_block={},
            agent_mode=agent_mode,
            specialized_facts=[
                {
                    "memory_id": f"{agent_mode}-1",
                    "content": specialized_content,
                }
            ],
        )
        return payload["session"]["instructions"]

    def test_chef_agent_instructions_are_specialized(self) -> None:
        """요리사 모드는 음식과 조리 중심 지시문을 사용해야 한다."""

        instructions = self._build_instructions(
            "chef",
            "사용자는 매운 음식을 좋아하고 양파를 싫어한다.",
        )

        self.assertIn("요리사 캐릭터 에이전트", instructions)
        self.assertIn("재료", instructions)
        self.assertIn("알레르기", instructions)
        self.assertIn("사용자는 매운 음식을 좋아하고 양파를 싫어한다.", instructions)
        self.assertNotIn("학습도우미 캐릭터 에이전트", instructions)

    def test_study_agent_instructions_are_specialized(self) -> None:
        """학습도우미 모드는 공부와 복습 중심 지시문을 사용해야 한다."""

        instructions = self._build_instructions(
            "study",
            "사용자는 미적분의 연쇄법칙을 어려워한다.",
        )

        self.assertIn("학습도우미 캐릭터 에이전트", instructions)
        self.assertIn("복습", instructions)
        self.assertIn("공부", instructions)
        self.assertIn("사용자는 미적분의 연쇄법칙을 어려워한다.", instructions)
        self.assertNotIn("요리사 캐릭터 에이전트", instructions)

    def test_unknown_agent_mode_falls_back_to_study(self) -> None:
        """잘못된 모드는 안전하게 학습도우미 모드로 처리한다."""

        instructions = self._build_instructions(
            "unknown",
            "사용자는 영어 단어 암기를 연습 중이다.",
        )

        self.assertIn("학습도우미 캐릭터 에이전트", instructions)
        self.assertIn("사용자는 영어 단어 암기를 연습 중이다.", instructions)


if __name__ == "__main__":
    unittest.main()
