"""RealtimeClient의 실행 중 에이전트 모드 전환 테스트."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from mindmate.realtime_client import RealtimeClient
from mindmate.state import session_state


class _FakeSock:
    """테스트에서 WebSocket이 열린 상태처럼 보이게 하는 최소 객체."""

    connected = True


class _FakeWebSocket:
    """RealtimeClient._is_socket_open()이 확인하는 sock 속성만 제공한다."""

    sock = _FakeSock()


class RealtimeClientAgentModeTest(unittest.TestCase):
    def setUp(self) -> None:
        """각 테스트가 이전 테스트의 세션 상태에 영향을 받지 않도록 초기화한다."""
        session_state.current_agent_mode = "study"
        session_state.session_ready_event.clear()

    def tearDown(self) -> None:
        """다음 테스트를 위해 준비 완료 이벤트를 비운다."""
        session_state.session_ready_event.clear()

    def test_update_agent_mode_sends_session_update_and_updates_state(self) -> None:
        """주제가 바뀌면 session.update를 보내고 현재 모드를 새 값으로 기록한다."""
        client = RealtimeClient(use_vad=False, agent_mode="study")
        client._ws = _FakeWebSocket()
        sent_events: list[dict] = []

        def fake_send_event(event: dict) -> None:
            sent_events.append(event)
            session_state.session_ready_event.set()

        client.send_event = fake_send_event  # type: ignore[method-assign]

        update_payload = {"type": "session.update", "session": {"instructions": "chef"}}
        with patch(
            "mindmate.realtime_client.session_config.build_session_update",
            return_value=update_payload,
        ) as build_session_update:
            changed = client.update_agent_mode("chef", timeout=0.01)

        self.assertTrue(changed)
        self.assertEqual(sent_events, [update_payload])
        self.assertEqual(session_state.current_agent_mode, "chef")
        build_session_update.assert_called_once_with(use_vad=False, agent_mode="chef")

    def test_update_agent_mode_skips_when_mode_is_already_current(self) -> None:
        """이미 같은 모드라면 불필요한 session.update를 보내지 않는다."""
        client = RealtimeClient(use_vad=False, agent_mode="study")
        client._ws = _FakeWebSocket()

        with patch(
            "mindmate.realtime_client.session_config.build_session_update",
        ) as build_session_update:
            changed = client.update_agent_mode("study", timeout=0.01)

        self.assertFalse(changed)
        build_session_update.assert_not_called()

    def test_update_agent_mode_skips_when_socket_is_closed(self) -> None:
        """소켓이 닫혀 있으면 세션 갱신을 시도하지 않고 안전하게 빠져나온다."""
        client = RealtimeClient(use_vad=False, agent_mode="study")
        client._ws = None

        with patch(
            "mindmate.realtime_client.session_config.build_session_update",
        ) as build_session_update:
            changed = client.update_agent_mode("chef", timeout=0.01)

        self.assertFalse(changed)
        self.assertEqual(session_state.current_agent_mode, "study")
        build_session_update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
