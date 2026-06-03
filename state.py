"""세션 상태와 공용 이벤트 전송 함수를 보관하는 모듈."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional


@dataclass
class SessionState:
    """현재 연결 상태와 응답 진행 상태를 담는 공용 상태 객체."""

    # 세션 연결 관련 상태
    session_id: Optional[str] = None
    is_connected: bool = False
    is_session_configured: bool = False
    session_ready_event: threading.Event = field(default_factory=threading.Event)

    # 현재 응답 관련 상태
    is_responding: bool = False
    current_response_id: Optional[str] = None

    # 마지막으로 서버 세션에 반영된 에이전트 모드다.
    # 모델이 모드 전환 도구를 호출했을 때 같은 모드로 불필요하게 재연결하지
    # 않도록 이 값을 기준으로 비교한다.
    current_agent_mode: str = "study"

    # 모델이 switch_agent_mode 도구를 호출하면 메인 입력 루프가 이 값을 읽고
    # 현재 Realtime 연결을 끊은 뒤 요청된 캐릭터로 새 세션을 연다.
    agent_mode_switch_requested: bool = False
    requested_agent_mode: Optional[str] = None
    requested_agent_score: Optional[float] = None
    requested_agent_reason: Optional[str] = None

    # 모델이 end_session 도구를 호출하면 True가 된다.
    # main.py는 이 값을 보고 사용자 입력 루프를 안전하게 종료한다.
    end_session_requested: bool = False

    # 스트리밍으로 들어오는 텍스트와 전사 조각을 차곡차곡 모아 둔다.
    accumulated_text: list[str] = field(default_factory=list)
    accumulated_transcript: list[str] = field(default_factory=list)

    # 오디오 응답 조각도 필요할 수 있어 함께 저장한다.
    accumulated_audio_chunks: list[bytes] = field(default_factory=list)

    # 최근 function call 정보를 남겨 디버깅에 활용할 수 있다.
    last_function_call: Optional[dict[str, Any]] = None

    # 오디오 조각이 들어올 때마다 바로 재생하고 싶으면 콜백을 연결한다.
    on_audio_delta: Optional[Callable[[bytes], None]] = None

    def reset_response(self) -> None:
        """응답 한 건이 끝났을 때 누적 버퍼를 모두 비운다."""
        self.is_responding = False
        self.current_response_id = None
        self.accumulated_text.clear()
        self.accumulated_transcript.clear()
        self.accumulated_audio_chunks.clear()
        self.last_function_call = None

    def get_full_text(self) -> str:
        """누적된 텍스트 조각을 하나의 문자열로 합친다."""
        return "".join(self.accumulated_text).strip()

    def get_full_transcript(self) -> str:
        """누적된 음성 전사 조각을 하나의 문자열로 합친다."""
        return "".join(self.accumulated_transcript).strip()


# 프로그램 전체에서 공유하는 세션 상태 인스턴스다.
session_state = SessionState()

# 실제 전송 함수는 RealtimeClient.connect() 시점에 주입된다.
_sender: Optional[Callable[[dict], None]] = None


def set_sender(fn: Callable[[dict], None]) -> None:
    """이벤트 전송에 사용할 실제 함수를 등록한다."""
    global _sender
    _sender = fn


def send_event(event: dict[str, Any]) -> None:
    """등록된 전송 함수를 통해 Realtime API로 이벤트를 보낸다."""
    if _sender is None:
        print("[STATE] Warning: sender is not registered, so the event was not sent.")
        return
    _sender(event)
