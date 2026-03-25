"""세션 상태와 응답 상태를 여러 모듈에서 함께 쓰기 위한 저장소."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional


@dataclass
class SessionState:
    """현재 연결과 응답 진행 상태를 저장한다."""

    # 세션 자체의 연결 상태
    session_id: Optional[str] = None
    is_connected: bool = False
    is_session_configured: bool = False
    session_ready_event: threading.Event = field(default_factory=threading.Event)

    # 현재 응답 하나에 대한 상태
    is_responding: bool = False
    current_response_id: Optional[str] = None

    # 응답 중간중간 들어오는 텍스트 조각을 누적 저장
    accumulated_text: list[str] = field(default_factory=list)
    accumulated_transcript: list[str] = field(default_factory=list)

    # 오디오 응답 조각을 모아둘 버퍼
    accumulated_audio_chunks: list[bytes] = field(default_factory=list)

    # 가장 최근 function call 정보
    last_function_call: Optional[dict[str, Any]] = None

    # 오디오가 도착할 때 즉시 재생하고 싶으면 콜백 함수를 연결해 쓸 수 있다.
    on_audio_delta: Optional[Callable[[bytes], None]] = None

    def reset_response(self) -> None:
        """응답 하나가 끝났을 때 임시 버퍼들을 비운다."""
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


# 프로그램 전체에서 공유하는 상태 객체다.
session_state = SessionState()

# 실제 전송 함수는 RealtimeClient가 연결 시점에 주입한다.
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
