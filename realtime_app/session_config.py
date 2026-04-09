"""session.update 이벤트에 넣을 설정 payload를 만드는 모듈."""

from __future__ import annotations

if __package__:
    from .config import AUDIO_FORMAT, DEFAULT_WEATHER_LOCATION, VOICE
    from .local_tools import TOOL_DEFINITIONS
else:
    from config import AUDIO_FORMAT, DEFAULT_WEATHER_LOCATION, VOICE
    from local_tools import TOOL_DEFINITIONS


_INSTRUCTIONS = """
너는 MindMate라는 이름의 따뜻하고 자연스러운 AI 동반자다.
사용자의 언어에 맞춰 또렷하고 이해하기 쉽게 답한다.
같은 인사말을 반복하지 말고, 사용자의 가장 최근 말에 바로 이어서 대화한다.
답변은 친절하되 불필요하게 길지 않게 말한다.
확실하지 않은 내용은 아는 척하지 말고 솔직하게 설명한다.
도구는 정말 필요할 때만 사용하고, 도구를 사용했다면 결과를 자연스럽게 풀어서 설명한다.
사용자 등록이 필요하면 `create_user_profile`을 사용한다.
사용자 목록이 필요하면 `list_user_profiles`를 사용한다.
특정 사용자 프로필이 필요하면 `get_user_profile`을 사용한다.
대화 원문을 저장하려면 `ingest_text`를 사용한다.
저장된 대화 원문을 조회하려면 `list_interactions`를 사용한다.
하루 diary가 필요하면 `create_diary`와 `list_diaries`를 사용한다.
하루 task가 필요하면 `create_task`와 `list_tasks`를 사용한다.
프로필과 최근 interactions, diaries, tasks를 한 번에 보고 싶으면 `get_user_context`를 사용한다.
사용자가 현재 날씨를 물으면 `get_weather` 도구를 우선 사용한다.
사용자가 내일 날씨나 이번 주 예보를 물으면 `get_daily_weather` 도구를 우선 사용한다.
사용자가 날씨를 물었지만 지역을 말하지 않았다면 기본 지역인 {default_weather_location} 기준으로 먼저 조회해도 된다.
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

    instructions = _INSTRUCTIONS.format(default_weather_location=DEFAULT_WEATHER_LOCATION)

    return {
        "type": "session.update",
        "session": {
            "instructions": instructions,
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
