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
            raise TimeoutError("[CLIENT] Timed out waiting for WebSocket connection.")

    def send_event(self, event: dict) -> None:
        """이벤트 dict를 JSON으로 직렬화해서 서버로 보낸다."""
        if self._ws is None:
            print("[CLIENT] Warning: WebSocket is not ready yet.")
            return

        try:
            with self._lock:
                # 연결이 끊긴 직후 늦게 도착한 이벤트는 무리해서 보내지 않고 건너뛴다.
                if not self._is_socket_open():
                    event_type = event.get("type", "unknown")
                    print(f"[CLIENT] Skipped send because socket is closed: {event_type}")
                    return
                self._ws.send(json.dumps(event, ensure_ascii=False))
        except Exception as exc:
            print(f"[CLIENT] Failed to send event: {exc}")

    def close(self) -> None:
        """의도적으로 연결을 닫는다."""
        self._closing = True
        if self._ws:
            self._ws.close()
            print("[CLIENT] Connection closed")

    def wait_connected(self, timeout: float = 10.0) -> bool:
        """정해진 시간 안에 연결되었는지 기다린다."""
        return self._connected_event.wait(timeout=timeout)

    def _on_open(self, ws: websocket.WebSocketApp) -> None:
        """소켓이 열리면 session.update를 보내 초기 설정을 맞춘다."""
        print(f"[CLIENT] WebSocket connected: {WS_URL}")
        self._retry_count = 0
        self._connected_event.set()
        session_state.is_connected = True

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
            print(f"[CLIENT] JSON 해석 오류: {exc}")
        except Exception as exc:
            print(f"[CLIENT] 메시지 처리 오류: {exc}")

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
        print(f"[CLIENT] Connection closed (code={close_status_code}, msg={close_msg})")

        if self._closing:
            return

        if self._retry_count < RECONNECT_MAX_RETRIES:
            self._retry_count += 1
            delay = RECONNECT_DELAY_SEC * self._retry_count
            print(
                f"[CLIENT] Reconnecting in {delay:.1f}s "
                f"({self._retry_count}/{RECONNECT_MAX_RETRIES})"
            )
            time.sleep(delay)
            try:
                self.connect()
            except Exception as exc:
                print(f"[CLIENT] 재연결에 실패했습니다: {exc}")
        else:
            print("[CLIENT] 최대 재연결 횟수에 도달했습니다.")

    def _on_error(self, ws: websocket.WebSocketApp, error: Exception) -> None:
        """WebSocket 계층에서 발생한 오류를 로그로 남긴다."""
        print(f"[CLIENT] WebSocket error: {error}")

    def _is_socket_open(self) -> bool:
        """현재 WebSocket 소켓이 실제로 연결된 상태인지 확인한다."""
        if self._ws is None:
            return False

        sock = getattr(self._ws, "sock", None)
        if sock is None:
            return False

        return bool(getattr(sock, "connected", False))
