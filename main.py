"""텍스트 기반 MindMate 클라이언트를 실행하는 진입점."""

from __future__ import annotations

import signal
import sys
import time
from argparse import ArgumentParser, Namespace

if __package__:
    from .agent_mode_router import normalize_agent_mode
    from .auto_persistence import (
        request_session_organize_now,
        schedule_user_utterance_save,
    )
    from .config import AGENT_MODE, API_KEY
    from .realtime_client import RealtimeClient
    from .state import send_event, session_state
else:
    from agent_mode_router import normalize_agent_mode
    from auto_persistence import request_session_organize_now, schedule_user_utterance_save
    from config import AGENT_MODE, API_KEY
    from realtime_client import RealtimeClient
    from state import send_event, session_state


def _check_api_key() -> None:
    """필수 환경 변수인 OPENAI_API_KEY가 있는지 확인한다."""
    if not API_KEY:
        print("[실행] OPENAI_API_KEY가 설정되어 있지 않습니다.")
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
        print("\n[실행] 종료합니다...")
        client.close()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)


def _submit_user_input(user_input: str, save_utterance: bool = True) -> None:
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
    if save_utterance:
        # 사용자가 실제로 입력한 첫 발화만 저장한다.
        # 모드 전환 때문에 같은 발화를 새 세션에 다시 보낼 때까지 저장하면
        # 장기 기억에 같은 문장이 두 번 남을 수 있으므로 재전송은 저장하지 않는다.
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
    agent_mode = normalize_agent_mode(args.agent or AGENT_MODE)
    _check_api_key()

    print("[실행] MindMate 실시간 클라이언트를 시작합니다.")
    print(f"[실행] 에이전트 모드: {agent_mode}")
    print("[실행] 종료하려면 Ctrl+C를 누르세요.")

    client = RealtimeClient(use_vad=False, agent_mode=agent_mode)
    _setup_signal_handler(client)
    session_user_inputs: list[str] = []

    try:
        client.connect()
        if not session_state.session_ready_event.wait(timeout=10):
            raise TimeoutError("[실행] 세션 설정 완료 응답을 기다리다 시간이 초과되었습니다.")

        print("[실행] 연결되었습니다. 메시지를 입력하세요. 종료하려면 q를 입력하세요.")

        while True:
            try:
                user_input = input("you > ").strip()
            except EOFError:
                break

            if user_input.lower() in {"q", "quit", "exit"}:
                break
            if not user_input:
                continue

            # 주제 판단은 로컬 키워드가 아니라 Realtime 모델의 switch_agent_mode
            # 도구 호출에 맡긴다. 모델이 다른 캐릭터가 맞다고 판단하면
            # 아래 루프에서 세션을 새로 열고 같은 입력을 다시 보낸다.
            session_user_inputs.append(user_input)
            should_save_utterance = True
            switch_attempts = 0

            while True:
                _submit_user_input(user_input, save_utterance=should_save_utterance)
                should_save_utterance = False

                timeout = 15.0
                elapsed = 0.0

                # 현재 응답이 끝날 때까지 잠깐 기다린 뒤 다음 입력을 받는다.
                while session_state.is_responding and elapsed < timeout:
                    time.sleep(0.1)
                    elapsed += 0.1

                if not session_state.agent_mode_switch_requested:
                    break

                switch_attempts += 1
                requested_mode = session_state.requested_agent_mode
                requested_score = session_state.requested_agent_score
                requested_reason = session_state.requested_agent_reason
                session_state.agent_mode_switch_requested = False
                session_state.requested_agent_mode = None
                session_state.requested_agent_score = None
                session_state.requested_agent_reason = None

                if switch_attempts > 2:
                    print("[세션] 모드 전환이 반복되어 이번 입력은 현재 세션에서 중단합니다.")
                    break

                if not requested_mode:
                    print("[세션] 모드 전환 요청에 대상 모드가 없어 재시작하지 않습니다.")
                    break

                score_text = f"{requested_score:.1f}" if requested_score is not None else "?"
                reason_text = f" 이유: {requested_reason}" if requested_reason else ""
                print(f"[세션] 모델 전환 판단: {requested_mode} 관련도 {score_text}/10.{reason_text}")

                if client.restart_with_agent_mode(requested_mode):
                    print("[세션] 새 캐릭터 세션에서 같은 입력을 다시 처리합니다.")
                    continue

                break

            if session_state.end_session_requested:
                # end_session 도구는 사용자가 대화를 끝내려 한다는 신호다.
                # 모델이 마지막 인사를 마친 뒤 루프를 빠져나와 연결을 정리한다.
                print("[실행] 대화 종료 요청을 받았습니다.")
                break

    except TimeoutError as exc:
        print(f"[실행] 연결에 실패했습니다: {exc}")
    except Exception as exc:
        print(f"[실행] 오류가 발생했습니다: {exc}")
    finally:
        transcript = _build_session_transcript(session_user_inputs)
        if transcript:
            request_session_organize_now(transcript)
        client.close()
        print("[실행] 종료되었습니다.")


if __name__ == "__main__":
    main()
