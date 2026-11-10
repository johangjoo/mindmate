"""텍스트 기반 MindMate 클라이언트를 실행하는 진입점."""

from __future__ import annotations

import signal
import sys
import time
from argparse import ArgumentParser, Namespace
from dataclasses import replace
from pathlib import Path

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
    proactive = parser.add_mutually_exclusive_group()
    proactive.add_argument('--proactive', dest='proactive', action='store_true', default=None,
                           help='Qwen3-VL 카메라 관측과 음성 허용 질문을 활성화한다.')
    proactive.add_argument('--no-proactive', dest='proactive', action='store_false',
                           help='설정과 관계없이 VLM 서비스와 장치를 비활성화한다.')
    proactive.add_argument('--proactive-v1', action='store_true', help='단일 사진의 집안 상황 규칙과 서버 날짜 기반 직접 알림을 활성화한다.')
    proactive.add_argument('--visual-intent', '--proactive-v2', dest='visual_intent', action='store_true',
                           help='단일 4B Visual Intent와 실제 공유 장치·음성 테스트 경로를 명시적으로 활성화한다.')
    parser.add_argument('--proactive-settings', default=str(Path(__file__).parent / 'proactive_v1/vlm_settings.json'))
    parser.add_argument('--visual-intent-settings', default=str(Path(__file__).parent / 'proactive_v2/visual_intent_settings.json'))
    parser.add_argument('--visual-intent-test-task', default=None, help='이 실행에서만 쓸 명시적 테스트 Task. 원격 기억에 쓰지 않는다.')
    parser.add_argument('--visual-intent-permission', action='store_true', help='실험용 허락 질문/YES/NO 경로를 사용한다.')
    args = parser.parse_args()
    if args.visual_intent_permission and not args.visual_intent:
        parser.error('--visual-intent-permission은 --visual-intent와 함께 사용합니다.')
    if args.visual_intent_test_task is not None and (not args.visual_intent or not args.visual_intent_test_task.strip()):
        parser.error('--visual-intent-test-task는 --visual-intent와 비어 있지 않은 Task가 필요합니다.')
    return args


def _start_proactive(args: Namespace):
    """선택적 서비스 장애는 일반 본 앱 실행을 막지 않는다. 비활성 상태에서는 장치를 열지 않는다."""
    service = None
    try:
        if getattr(args, 'proactive_v1', False):
            return _start_rule_v1(args)
        if getattr(args, 'visual_intent', False):
            return _start_visual_intent(args)
        if __package__:
            from .proactive_v1.service import ProactiveService
            from .proactive_v1.vlm_config import VLMSettings
            from .proactive_v1.config import Settings
            from .proactive_v1.laptop import LaptopSettings
        else:
            from proactive_v1.service import ProactiveService
            from proactive_v1.vlm_config import VLMSettings
            from proactive_v1.config import Settings
            from proactive_v1.laptop import LaptopSettings
        settings = VLMSettings.from_json(args.proactive_settings)
        if args.proactive is not None:
            settings = replace(settings, enabled=args.proactive)
        if not settings.enabled:
            return None
        root = Path(__file__).parent / 'proactive_v1'
        service = ProactiveService(settings, session_state,
            agent_settings=Settings.from_json(root / 'settings.json'),
            device_settings=replace(LaptopSettings.from_json(root / 'laptop_settings.json'), semantic_models=False))
        service.start()
        print('[Proactive] 상태: /proactive status, 끄기: /proactive off, 허락 응답: 음성 또는 콘솔 YES/NO')
        return service
    except Exception as exc:
        if service is not None:
            service.close()
        print(f'[Proactive] 시작 보류 ({type(exc).__name__}). 일반 대화는 계속 사용할 수 있습니다.')
        return None


def _start_rule_v1(args: Namespace):
    if __package__:
        from .proactive_v1.rule_service import RuleBasedService
        from .proactive_v1.vlm_config import VLMSettings
        from .proactive_v1.laptop import LaptopSettings
    else:
        from proactive_v1.rule_service import RuleBasedService
        from proactive_v1.vlm_config import VLMSettings
        from proactive_v1.laptop import LaptopSettings
    root = Path(__file__).parent / 'proactive_v1'
    settings = replace(VLMSettings.from_json(args.proactive_settings), enabled=True)
    service = RuleBasedService(settings, session_state,
        device_settings=replace(LaptopSettings.from_json(root / 'laptop_settings.json'), semantic_models=False))
    try:
        service.start()
    except Exception:
        service.close()
        raise
    print('[Proactive V1] 단일 사진 규칙 + 서버 Task 직접 알림. /proactive status, pause, on, off')
    return service


def _start_visual_intent(args: Namespace):
    """기존 --proactive factory를 바꾸지 않고 새 경로만 선택한다."""
    if __package__:
        from .proactive_v2.visual_intent_live import VisualIntentLiveService
        from .proactive_v2.visual_intent_bridge import IntentBridgeSettings
        from .proactive_v1.vlm_config import VLMSettings
        from .proactive_v1.laptop import LaptopSettings
        from .proactive_v1.config import Settings
    else:
        from proactive_v2.visual_intent_live import VisualIntentLiveService
        from proactive_v2.visual_intent_bridge import IntentBridgeSettings
        from proactive_v1.vlm_config import VLMSettings
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.config import Settings
    root = Path(__file__).parent / 'proactive_v1'
    intent = replace(IntentBridgeSettings.from_json(args.visual_intent_settings), enabled=True, route='visual_intent_experimental')
    settings = replace(VLMSettings.from_json(args.proactive_settings), enabled=True,
                       max_pixels=intent.max_pixels,max_new_tokens=intent.max_new_tokens,
                       inference_interval_seconds=intent.analysis_interval_seconds)
    service = VisualIntentLiveService(settings, session_state, intent_settings=intent,
        agent_settings=Settings.from_json(root / 'settings.json'),
        device_settings=replace(LaptopSettings.from_json(root / 'laptop_settings.json'), semantic_models=False),
        test_task=args.visual_intent_test_task,
        permission_mode=getattr(args,'visual_intent_permission',False))
    try:
        service.start()
    except BaseException:
        service.close()
        raise
    print('[VisualIntent] 강도: /proactive level low|medium|high, 설정: /proactive settings, 개입 중지/재개: /proactive pause|on, 장치 종료: /proactive off')
    return service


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
    proactive_service = None

    try:
        client.connect()
        if not session_state.session_ready_event.wait(timeout=10):
            raise TimeoutError("[실행] 세션 설정 완료 응답을 기다리다 시간이 초과되었습니다.")
        proactive_service = _start_proactive(args)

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
            if proactive_service is not None:
                if user_input == '/proactive status':
                    proactive_service.emit(proactive_service.status())
                    continue
                if user_input == '/proactive off':
                    if getattr(proactive_service.agent, 'companion', None):
                        proactive_service.handle_text('/proactive pause')
                    proactive_service.close()
                    proactive_service = None
                    print('[Proactive] 관측과 음성 개입을 종료했습니다.')
                    continue
                if proactive_service.handle_text(user_input):
                    continue

            # 주제 판단은 로컬 키워드가 아니라 Realtime 모델의 switch_agent_mode
            # 도구 호출에 맡긴다. 모델이 다른 캐릭터가 맞다고 판단하면
            # 아래 루프에서 세션을 새로 열고 같은 입력을 다시 보낸다.
            session_user_inputs.append(user_input)
            should_save_utterance = True
            switch_attempts = 0

            while True:
                if proactive_service is not None:
                    proactive_service.submit_user_input(
                        lambda: _submit_user_input(user_input, save_utterance=should_save_utterance))
                else:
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
        if proactive_service is not None:
            proactive_service.close()
        transcript = _build_session_transcript(session_user_inputs)
        if transcript:
            request_session_organize_now(transcript)
        client.close()
        print("[실행] 종료되었습니다.")


if __name__ == "__main__":
    main()
