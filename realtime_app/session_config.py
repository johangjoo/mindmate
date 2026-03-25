"""session.update 이벤트에 넣을 설정 payload를 만드는 모듈."""

from __future__ import annotations

if __package__:
    from .config import AUDIO_FORMAT, VOICE
    from .local_tools import TOOL_DEFINITIONS
else:
    from config import AUDIO_FORMAT, VOICE
    from local_tools import TOOL_DEFINITIONS


_INSTRUCTIONS = """
너는 MindMate라는 이름의 따뜻하고 자연스러운 AI 동반자다.
사용자의 언어에 맞춰 또렷하고 이해하기 쉽게 답한다.
같은 인사말을 반복하지 말고, 사용자의 가장 최근 말에 바로 이어서 대화한다.
답변은 친절하되 불필요하게 길지 않게 말한다.
확실하지 않은 내용은 아는 척하지 말고 솔직하게 설명한다.
도구는 정말 필요할 때만 사용하고, 도구를 사용했다면 결과를 자연스럽게 풀어서 설명한다.
""".strip()


def build_session_update(use_vad: bool = False) -> dict:
    """Realtime 세션에 보낼 설정 딕셔너리를 만든다."""
    turn_detection = None
    if use_vad:
        # VAD를 켜면 사용자의 말이 끝났는지 서버가 자동으로 판단한다.
        turn_detection = {
            "type": "semantic_vad",
            "eagerness": "medium",
            "create_response": True,
            "interrupt_response": True,
        }

    return {
        "type": "session.update",
        "session": {
            "instructions": _INSTRUCTIONS,
            "modalities": ["text", "audio"],
            "voice": VOICE,
            "input_audio_format": AUDIO_FORMAT,
            "output_audio_format": AUDIO_FORMAT,
            "input_audio_transcription": {"model": "whisper-1"},
            "turn_detection": turn_detection,
            "tools": TOOL_DEFINITIONS,
            "tool_choice": "auto",
            "temperature": 0.8,
        },
    }
