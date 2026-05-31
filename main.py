"""텍스트 기반 MindMate 클라이언트를 실행하는 진입점."""

from __future__ import annotations

import signal
import sys
import time
from argparse import ArgumentParser, Namespace

if __package__:
    from .auto_persistence import (
        request_session_organize_now,
        schedule_user_utterance_save,
    )
    from .config import AGENT_MODE, API_KEY
    from .realtime_client import RealtimeClient
    from .state import send_event, session_state
else:
    from auto_persistence import request_session_organize_now, schedule_user_utterance_save
    from config import AGENT_MODE, API_KEY
    from realtime_client import RealtimeClient
    from state import send_event, session_state


def _check_api_key() -> None:
    """필수 환경 변수인 OPENAI_API_KEY가 있는지 확인한다."""
    if not API_KEY:
        print("[MAIN] OPENAI_API_KEY is not set.")
        sys.exit(1)


def _parse_args() -> Namespace:
    """콘솔 앱 실행 옵션을 읽는다.

    에이전트 모드는 환경 변수로도 바꿀 수 있지만,
    개발 중에는 실행할 때 바로 바꾸는 편이 편하다.
    그래서 `--agent chef` 또는 `--agent study` 옵션을 함께 지원한다.
    """

    parser = ArgumentParser(description="MindMate realtime console client")
    parser.add_argument(
        "--agent",
        choices=["chef", "study"],
        default=None,
        help="사용할 캐릭터 에이전트 모드다. chef 또는 study를 선택한다.",
    )
    return parser.parse_args()


def _setup_signal_handler(client: RealtimeClient) -> None:
    """Ctrl+C가 들어오면 WebSocket을 정리하고 프로그램을 종료한다."""

    def _shutdown(sig, frame) -> None:
        print("\n[MAIN] Shutting down...")
        client.close()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)


def _submit_user_input(user_input: str) -> None:
    """사용자 텍스트 입력 한 건을 Realtime API로 보낸다.

    여기서 하는 일은 세 가지다.
    1. 사용자 메시지를 Realtime API에 전송한다.
    2. 같은 내용을 메모리 저장용 background thread에 넘긴다.
    3. 모델 응답 생성을 요청한다.
    """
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

    # 메모리 저장은 응답 속도를 막지 않도록 백그라운드에서 처리한다.
    schedule_user_utterance_save(user_input, source="text_input")

    # 곧 응답이 시작될 예정이므로 상태를 먼저 응답 대기 상태로 바꾼다.
    session_state.is_responding = True
    send_event({"type": "response.create"})


def _build_session_transcript(user_inputs: list[str]) -> str:
    """이번 콘솔 세션에서 사용자가 입력한 문장을 서버 정리용 원문으로 합친다.

    메모리 API는 역할이 포함된 대화 원문을 세션 단위로 저장한다.
    콘솔 모드에서는 음성 전사 대신 사용자가 입력한 텍스트를 `USER:` 접두사로 묶어 보낸다.
    """

    lines = [f"USER: {text.strip()}" for text in user_inputs if text.strip()]
    return "\n".join(lines)


def main() -> None:
    """콘솔 입력 루프를 돌면서 Realtime 세션과 대화한다."""
    args = _parse_args()
    agent_mode = args.agent or AGENT_MODE
    _check_api_key()

    print("[MAIN] Starting MindMate realtime client")
    print(f"[MAIN] Agent mode: {agent_mode}")
    print("[MAIN] Press Ctrl+C to exit")

    client = RealtimeClient(use_vad=False, agent_mode=agent_mode)
    _setup_signal_handler(client)
    session_user_inputs: list[str] = []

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

            session_user_inputs.append(user_input)
            _submit_user_input(user_input)

            timeout = 15.0
            elapsed = 0.0

            # 현재 응답이 끝날 때까지 잠깐 기다린 뒤 다음 입력을 받는다.
            while session_state.is_responding and elapsed < timeout:
                time.sleep(0.1)
                elapsed += 0.1

            if session_state.end_session_requested:
                # end_session 도구는 사용자가 대화를 끝내려 한다는 신호다.
                # 모델이 마지막 인사를 마친 뒤 루프를 빠져나와 연결을 정리한다.
                print("[MAIN] End session requested by model tool.")
                break

    except TimeoutError as exc:
        print(f"[MAIN] 연결에 실패했습니다: {exc}")
    except Exception as exc:
        print(f"[MAIN] Error: {exc}")
    finally:
        transcript = _build_session_transcript(session_user_inputs)
        if transcript:
            request_session_organize_now(transcript)
        client.close()
        print("[MAIN] Closed")


if __name__ == "__main__":
    main()
