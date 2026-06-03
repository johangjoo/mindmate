"""RealtimeClient의 실행 중 에이전트 모드 재시작 테스트."""

from __future__ import annotations

import unittest

from mindmate.realtime_client import RealtimeClient
from mindmate.state import session_state


class _FakeWebSocket:
    """테스트에서 닫힘 여부만 확인할 수 있는 최소 WebSocket 대역이다."""

    def __init__(self) -> None:
        self.close_count = 0

    def close(self) -> None:
        """RealtimeClient가 기존 연결을 닫았는지 기록한다."""
        self.close_count += 1


class RealtimeClientAgentModeTest(unittest.TestCase):
    def setUp(self) -> None:
        """각 테스트가 이전 테스트의 세션 상태에 영향을 받지 않도록 초기화한다."""
        session_state.current_agent_mode = "study"
        session_state.is_session_configured = True
        session_state.session_ready_event.clear()

    def tearDown(self) -> None:
        """다음 테스트를 위해 준비 완료 이벤트를 비운다."""
        session_state.session_ready_event.clear()

    def test_restart_with_agent_mode_closes_socket_and_connects_again(self) -> None:
        """주제가 바뀌면 기존 소켓을 닫고 새 모드로 connect를 다시 호출한다."""
        client = RealtimeClient(use_vad=False, agent_mode="study")
        fake_ws = _FakeWebSocket()
        client._ws = fake_ws
        connect_calls: list[str | None] = []

        def fake_connect() -> None:
            connect_calls.append(client._agent_mode)
            session_state.session_ready_event.set()

        client.connect = fake_connect  # type: ignore[method-assign]

        changed = client.restart_with_agent_mode("chef", timeout=0.01)

        self.assertTrue(changed)
        self.assertEqual(fake_ws.close_count, 1)
        self.assertEqual(connect_calls, ["chef"])
        self.assertEqual(session_state.current_agent_mode, "chef")

    def test_restart_with_agent_mode_skips_when_mode_is_already_current(self) -> None:
        """이미 같은 모드라면 불필요하게 WebSocket을 재시작하지 않는다."""
        client = RealtimeClient(use_vad=False, agent_mode="study")
        fake_ws = _FakeWebSocket()
        client._ws = fake_ws
        connect_calls: list[str | None] = []

        def fake_connect() -> None:
            connect_calls.append(client._agent_mode)

        client.connect = fake_connect  # type: ignore[method-assign]

        changed = client.restart_with_agent_mode("study", timeout=0.01)

        self.assertFalse(changed)
        self.assertEqual(fake_ws.close_count, 0)
        self.assertEqual(connect_calls, [])


if __name__ == "__main__":
    unittest.main()
