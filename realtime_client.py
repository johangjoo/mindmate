"""OpenAI Realtime API와 WebSocket으로 통신하는 클라이언트."""

from __future__ import annotations

import json
import threading
import time
from typing import Optional

try:
    import websocket
except ImportError:
    websocket = None

if __package__:
    from . import handlers  # noqa: F401
    from . import session_config
    from .agent_mode_router import normalize_agent_mode
    from .config import (
        REALTIME_HEADERS,
        RECONNECT_DELAY_SEC,
        RECONNECT_MAX_RETRIES,
        WS_URL,
    )
    from .event_router import router
    from .state import session_state, set_sender
else:
    import handlers  # noqa: F401
    import session_config
    from agent_mode_router import normalize_agent_mode
    from config import (
        REALTIME_HEADERS,
        RECONNECT_DELAY_SEC,
        RECONNECT_MAX_RETRIES,
        WS_URL,
    )
    from event_router import router
    from state import session_state, set_sender


class RealtimeClient:
    """WebSocket 연결 생성, 이벤트 수신, 재연결을 맡는 클라이언트."""

    def __init__(self, use_vad: bool = False, agent_mode: str | None = None) -> None:
        self._use_vad = use_vad
        self._agent_mode = agent_mode
        self._ws: Optional[websocket.WebSocketApp] = None
        self._ws_thread: Optional[threading.Thread] = None
        self._connected_event = threading.Event()
        self._lock = threading.Lock()
        self._retry_count = 0
        self._closing = False

    def connect(self) -> None:
        """WebSocket을 열고 연결 완료까지 기다린다."""
        if websocket is None:
            raise ModuleNotFoundError(
                "websocket-client 패키지가 없습니다. "
                "pip install websocket-client 로 설치해 주세요."
            )

        self._connected_event.clear()
        self._closing = False
        self._ws = websocket.WebSocketApp(
            WS_URL,
            header=REALTIME_HEADERS,
            on_open=self._on_open,
            on_message=self._on_message,
            on_close=self._on_close,
            on_error=self._on_error,
        )

        # 다른 모듈에서 state.send_event(...)를 부르면 이 클라이언트를 통해 실제 전송되도록 연결한다.
        set_sender(self.send_event)

        self._ws_thread = threading.Thread(
            target=self._ws.run_forever,
            kwargs={"reconnect": 0},
            daemon=True,
            name="RealtimeWSThread",
        )
        self._ws_thread.start()

        if not self._connected_event.wait(timeout=10):
            raise TimeoutError("[연결] WebSocket 연결을 기다리다 시간이 초과되었습니다.")

    def send_event(self, event: dict) -> None:
        """이벤트 dict를 JSON으로 직렬화해서 서버로 보낸다."""
        if self._ws is None:
            print("[연결] WebSocket이 아직 준비되지 않았습니다.")
            return

        try:
            with self._lock:
                # 연결이 끊긴 직후 늦게 도착한 이벤트는 무리해서 보내지 않고 건너뛴다.
                if not self._is_socket_open():
                    event_type = event.get("type", "unknown")
                    print(f"[연결] 소켓이 닫혀 이벤트 전송을 건너뜁니다: {event_type}")
                    return
                self._ws.send(json.dumps(event, ensure_ascii=False))
        except Exception as exc:
            print(f"[연결] 이벤트 전송에 실패했습니다: {exc}")

    def close(self) -> None:
        """의도적으로 연결을 닫는다."""
        self._closing = True
        if self._ws:
            self._ws.close()
            print("[연결] 연결을 닫았습니다.")

    def wait_connected(self, timeout: float = 10.0) -> bool:
        """정해진 시간 안에 연결되었는지 기다린다."""
        return self._connected_event.wait(timeout=timeout)

    def update_agent_mode(self, agent_mode: str, timeout: float = 5.0) -> bool:
        """대화 주제가 바뀌었을 때 새 에이전트 지침을 Realtime 세션에 반영한다.

        반환값은 실제로 모드 전환을 시도해 성공했는지를 뜻한다. 이미 같은 모드면
        아무 이벤트도 보내지 않고 False를 반환한다.
        """
        next_mode = normalize_agent_mode(agent_mode)
        current_mode = normalize_agent_mode(self._agent_mode)
        if next_mode == current_mode and session_state.current_agent_mode == next_mode:
            return False

        if not self._is_socket_open():
            print("[세션] 모드 전환을 건너뜁니다. WebSocket이 아직 열려 있지 않습니다.")
            return False

        print(f"[세션] 에이전트 모드 전환: {current_mode} -> {next_mode}")
        # session.updated 응답을 새로 기다리기 위해 준비 완료 이벤트를 비운다.
        # 이 확인이 끝난 뒤 사용자 메시지를 보내야, 같은 입력에 대한 응답이
        # 이전 캐릭터 지침으로 생성되는 일을 줄일 수 있다.
        session_state.session_ready_event.clear()
        update_event = session_config.build_session_update(
            use_vad=self._use_vad,
            agent_mode=next_mode,
        )
        self.send_event(update_event)

        if not session_state.session_ready_event.wait(timeout=timeout):
            print("[세션] 모드 전환 확인 시간이 초과되었습니다. 기존 설정으로 계속합니다.")
            return False

        self._agent_mode = next_mode
        session_state.current_agent_mode = next_mode
        return True

    def _on_open(self, ws: websocket.WebSocketApp) -> None:
        """소켓이 열리면 session.update를 보내 초기 설정을 맞춘다."""
        print(f"[연결] WebSocket 연결 완료: {WS_URL}")
        self._retry_count = 0
        self._connected_event.set()
        session_state.is_connected = True
        session_state.current_agent_mode = normalize_agent_mode(self._agent_mode)

        update_event = session_config.build_session_update(
            use_vad=self._use_vad,
            agent_mode=self._agent_mode,
        )
        self.send_event(update_event)

    def _on_message(self, ws: websocket.WebSocketApp, message: str) -> None:
        """서버에서 받은 JSON 메시지를 이벤트 라우터로 넘긴다."""
        try:
            event = json.loads(message)
            router.route(event)
        except json.JSONDecodeError as exc:
            print(f"[연결] JSON 해석 오류: {exc}")
        except Exception as exc:
            print(f"[연결] 메시지 처리 오류: {exc}")

    def _on_close(
        self,
        ws: websocket.WebSocketApp,
        close_status_code: Optional[int],
        close_msg: Optional[str],
    ) -> None:
        """연결이 닫히면 상태를 정리하고 필요하면 재연결한다."""
        session_state.is_connected = False
        session_state.is_session_configured = False
        session_state.session_ready_event.clear()
        self._connected_event.clear()
        print(f"[연결] 연결이 닫혔습니다. code={close_status_code}, msg={close_msg}")

        if self._closing:
            return

        if self._retry_count < RECONNECT_MAX_RETRIES:
            self._retry_count += 1
            delay = RECONNECT_DELAY_SEC * self._retry_count
            print(
                f"[연결] {delay:.1f}초 뒤 재연결합니다. "
                f"({self._retry_count}/{RECONNECT_MAX_RETRIES})"
            )
            time.sleep(delay)
            try:
                self.connect()
            except Exception as exc:
                print(f"[연결] 재연결에 실패했습니다: {exc}")
        else:
            print("[연결] 최대 재연결 횟수에 도달했습니다.")

    def _on_error(self, ws: websocket.WebSocketApp, error: Exception) -> None:
        """WebSocket 계층에서 발생한 오류를 로그로 남긴다."""
        print(f"[연결] WebSocket 오류: {error}")

    def _is_socket_open(self) -> bool:
        """현재 WebSocket 소켓이 실제로 연결된 상태인지 확인한다."""
        if self._ws is None:
            return False

        sock = getattr(self._ws, "sock", None)
        if sock is None:
            return False

        return bool(getattr(sock, "connected", False))
