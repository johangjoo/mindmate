"""모드 전환 function call 처리 테스트."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from mindmate.handlers import function_call_handler
from mindmate.state import session_state


class FunctionCallHandlerSwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        """모드 전환 관련 공유 상태를 테스트마다 초기화한다."""
        session_state.agent_mode_switch_requested = False
        session_state.requested_agent_mode = None
        session_state.requested_agent_score = None
        session_state.requested_agent_reason = None
        session_state.is_responding = True

    def tearDown(self) -> None:
        """다음 테스트에 영향을 주지 않도록 공유 상태를 비운다."""
        session_state.agent_mode_switch_requested = False
        session_state.requested_agent_mode = None
        session_state.requested_agent_score = None
        session_state.requested_agent_reason = None
        session_state.reset_response()

    def test_switch_agent_mode_stops_followup_response(self) -> None:
        """모드 전환 도구는 이전 세션의 후속 response.create를 만들지 않는다."""
        session_state.current_agent_mode = "study"
        sent_events: list[dict] = []
        function_call = {
            "name": "switch_agent_mode",
            "call_id": "call_1",
            "arguments": json.dumps(
                {"mode": "chef", "score": 8, "reason": "요리 질문이다."}
            ),
        }

        with patch(
            "mindmate.handlers.function_call_handler.send_event",
            side_effect=sent_events.append,
        ):
            function_call_handler._process_function_calls([function_call])

        self.assertTrue(session_state.agent_mode_switch_requested)
        self.assertEqual(session_state.requested_agent_mode, "chef")
        self.assertEqual(session_state.requested_agent_score, 8.0)
        self.assertEqual(session_state.requested_agent_reason, "요리 질문이다.")
        self.assertEqual(len(sent_events), 1)
        self.assertEqual(sent_events[0]["type"], "conversation.item.create")
        self.assertNotIn({"type": "response.create"}, sent_events)
        self.assertFalse(session_state.is_responding)

    def test_same_mode_switch_request_creates_followup_response(self) -> None:
        """이미 같은 모드로 전환하라는 요청은 재시작하지 않고 답변을 이어 만든다."""
        session_state.current_agent_mode = "study"
        sent_events: list[dict] = []
        function_call = {
            "name": "switch_agent_mode",
            "call_id": "call_1",
            "arguments": json.dumps({"mode": "study", "score": 9}),
        }

        with patch(
            "mindmate.handlers.function_call_handler.send_event",
            side_effect=sent_events.append,
        ):
            function_call_handler._process_function_calls([function_call])

        self.assertFalse(session_state.agent_mode_switch_requested)
        self.assertIsNone(session_state.requested_agent_mode)
        self.assertEqual(sent_events[-1], {"type": "response.create"})
        self.assertTrue(session_state.is_responding)

    def test_low_score_switch_request_creates_followup_response(self) -> None:
        """7점 미만 전환 요청은 재시작하지 않고 현재 세션에서 답변을 이어 만든다."""
        session_state.current_agent_mode = "study"
        sent_events: list[dict] = []
        function_call = {
            "name": "switch_agent_mode",
            "call_id": "call_1",
            "arguments": json.dumps({"mode": "chef", "score": 6.5}),
        }

        with patch(
            "mindmate.handlers.function_call_handler.send_event",
            side_effect=sent_events.append,
        ):
            function_call_handler._process_function_calls([function_call])

        self.assertFalse(session_state.agent_mode_switch_requested)
        self.assertIsNone(session_state.requested_agent_mode)
        self.assertEqual(sent_events[-1], {"type": "response.create"})
        self.assertTrue(session_state.is_responding)


if __name__ == "__main__":
    unittest.main()
