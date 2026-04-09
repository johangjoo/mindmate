"""텍스트 기반 realtime 앱을 실행하는 진입점."""

from __future__ import annotations

import signal
import sys
import time

if __package__:
    from .auto_persistence import schedule_user_utterance_save
    from .config import API_KEY
    from .realtime_client import RealtimeClient
    from .state import send_event, session_state
else:
    from auto_persistence import schedule_user_utterance_save
    from config import API_KEY
    from realtime_client import RealtimeClient
    from state import send_event, session_state


def _check_api_key() -> None:
    """API 키가 없으면 프로그램을 시작하지 않는다."""
    if not API_KEY:
        print("[MAIN] OPENAI_API_KEY is not set.")
        sys.exit(1)


def _setup_signal_handler(client: RealtimeClient) -> None:
    """Ctrl+C를 눌렀을 때 연결을 정리하고 종료하도록 만든다."""
    def _shutdown(sig, frame) -> None:
        print("\n[MAIN] Shutting down...")
        client.close()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)


def _submit_user_input(user_input: str) -> None:
    """텍스트 입력 1건을 서버로 보내고 자동 저장도 함께 예약한다."""

    send_event(
        {
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": user_input}],
            },
        }
    )

    # DB 저장은 네트워크 지연이 생길 수 있어 백그라운드 스레드로 넘긴다.
    schedule_user_utterance_save(user_input, source="text_input")

    # 방금 보낸 입력을 바탕으로 응답 생성을 요청한다.
    # 응답 시작 이벤트가 아주 잠깐 늦게 와도 프롬프트가 먼저 다시 뜨지 않도록
    # 여기서 먼저 응답 대기 상태를 켜 둔다.
    session_state.is_responding = True
    send_event({"type": "response.create"})


def main() -> None:
    """프로그램 시작부터 사용자 입력 루프까지 전체 흐름을 실행한다."""
    _check_api_key()

    print("[MAIN] Starting MindMate realtime client")
    print("[MAIN] Press Ctrl+C to exit")

    client = RealtimeClient(use_vad=False)
    _setup_signal_handler(client)

    try:
        client.connect()
        if not session_state.session_ready_event.wait(timeout=10):
            raise TimeoutError("[MAIN] Timed out waiting for session.updated")
        print("[MAIN] Connected. Type a message, or enter 'q' to quit.")

        while True:
            try:
                user_input = input("you > ").strip()
            except EOFError:
                break

            if user_input.lower() in {"q", "quit", "exit"}:
                break
            if not user_input:
                continue

            _submit_user_input(user_input)

            timeout = 15.0
            elapsed = 0.0
            # 응답이 끝날 때까지 잠깐 기다린 뒤 다음 입력을 받는다.
            while session_state.is_responding and elapsed < timeout:
                time.sleep(0.1)
                elapsed += 0.1

    except TimeoutError as exc:
        print(f"[MAIN] Connection failed: {exc}")
    except Exception as exc:
        print(f"[MAIN] Error: {exc}")
    finally:
        client.close()
        print("[MAIN] Closed")


if __name__ == "__main__":
    main()
