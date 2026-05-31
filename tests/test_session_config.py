"""세션 지시문 에이전트 스위칭을 검증하는 테스트."""

from __future__ import annotations

import unittest

from mindmate import session_config
from mindmate.config import MODEL, VOICE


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

        self.assertIn("모든 사용자에게 보이는 답변은 반드시 `[요리사]`로 시작한다.", instructions)
        self.assertIn("차분하고 노련한 주방 파트너", instructions)
        self.assertIn("재료", instructions)
        self.assertIn("알레르기", instructions)
        self.assertIn("사용자는 매운 음식을 좋아하고 양파를 싫어한다.", instructions)
        self.assertNotIn("반드시 `[학습도우미]`로 시작한다.", instructions)

    def test_study_agent_instructions_are_specialized(self) -> None:
        """학습도우미 모드는 공부와 복습 중심 지시문을 사용해야 한다."""

        instructions = self._build_instructions(
            "study",
            "사용자는 미적분의 연쇄법칙을 어려워한다.",
        )

        self.assertIn("모든 사용자에게 보이는 답변은 반드시 `[학습도우미]`로 시작한다.", instructions)
        self.assertIn("차분하고 단정한 튜터", instructions)
        self.assertIn("복습", instructions)
        self.assertIn("공부", instructions)
        self.assertIn("사용자는 미적분의 연쇄법칙을 어려워한다.", instructions)
        self.assertNotIn("반드시 `[요리사]`로 시작한다.", instructions)

    def test_unknown_agent_mode_falls_back_to_study(self) -> None:
        """잘못된 모드는 안전하게 학습도우미 모드로 처리한다."""

        instructions = self._build_instructions(
            "unknown",
            "사용자는 영어 단어 암기를 연습 중이다.",
        )

        self.assertIn("모든 사용자에게 보이는 답변은 반드시 `[학습도우미]`로 시작한다.", instructions)
        self.assertIn("사용자는 영어 단어 암기를 연습 중이다.", instructions)

    def test_realtime_session_payload_uses_ga_audio_shape(self) -> None:
        """Realtime 세션 설정은 서버가 거절하는 예전 필드를 포함하지 않아야 한다."""

        payload = session_config.build_session_update(
            user_profile={},
            memory_block={},
            agent_mode="study",
            specialized_facts=[],
        )
        session = payload["session"]

        self.assertNotIn("modalities", session)
        self.assertNotIn("voice", session)
        self.assertNotIn("input_audio_format", session)
        self.assertNotIn("input_audio_transcription", session)
        self.assertNotIn("output_audio_format", session)
        self.assertNotIn("temperature", session)
        self.assertNotIn("turn_detection", session)
        self.assertEqual(session["model"], MODEL)
        self.assertEqual(session["output_modalities"], ["audio"])
        self.assertEqual(
            session["audio"]["input"]["format"],
            {"type": "audio/pcm", "rate": 24000},
        )
        self.assertIsNone(session["audio"]["input"]["turn_detection"])
        self.assertEqual(
            session["audio"]["output"]["format"],
            {"type": "audio/pcm", "rate": 24000},
        )
        self.assertEqual(session["audio"]["output"]["voice"], VOICE)


if __name__ == "__main__":
    unittest.main()
