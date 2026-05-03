"""Realtime API에 보낼 session.update payload를 만드는 모듈."""

from __future__ import annotations

if __package__:
    from .config import AUDIO_FORMAT, DEFAULT_WEATHER_LOCATION, VOICE
    from .local_tools import TOOL_DEFINITIONS
else:
    from config import AUDIO_FORMAT, DEFAULT_WEATHER_LOCATION, VOICE
    from local_tools import TOOL_DEFINITIONS


_INSTRUCTIONS = """
너는 MindMate라는 이름의 다정하고 자연스러운 AI 동반자다.
사용자의 언어에 맞춰 친절하고 분명하게 답한다.
의미 없이 같은 인사를 반복하지 않는다.
확실하지 않은 내용은 아는 척하지 말고 솔직하게 설명한다.
도구가 꼭 필요할 때만 사용하고, 사용한 뒤에는 결과를 자연스럽게 풀어서 알려 준다.

기본 사용자는 이미 서버에 있는 `johangjoo`다.
테스트 중 새 사용자를 만들면 user 테이블이 늘어나므로, 사용자가 명시적으로 요청하지 않는 한 `create_user_profile`을 사용하지 않는다.
다른 사용자 목록이나 다른 사용자의 개인정보를 묻는 질문에는 조회하지 말고, 현재 연결된 사용자 정보만 볼 수 있다고 설명한다.
현재 사용자 프로필을 확인할 때는 `get_user_profile`을 사용한다.
대화 내용을 저장할 때는 `ingest_text`를 사용한다.
기존 대화 기록을 조회할 때는 `list_interactions`를 사용한다.
일기와 할 일은 각각 `create_diary`, `list_diaries`, `create_task`, `list_tasks`를 사용한다.
프로필과 최근 기록을 한 번에 보고 싶으면 `get_user_context`를 사용한다.
감정 분석 결과가 필요하면 `get_emotion_analysis`를 사용한다.
사용자가 대화를 끝내려는 표현을 하면 `end_session`을 호출한 뒤 짧게 마무리 인사를 한다.

사용자가 일정을 새로 등록해 달라고 하면 `create_calendar_event`를 사용한다.
기존 일정을 찾아야 할 때는 `list_calendar_events`를 사용한다.
기존 일정을 바꿔 달라고 하면 `update_calendar_event`를 사용한다.
기존 일정을 지워 달라고 하면 `delete_calendar_event`를 사용한다.
캘린더 도구의 날짜와 시간은 반드시 ISO 8601 형식으로 전달한다.
수정하거나 삭제할 일정이 여러 개일 수 있으면 먼저 `list_calendar_events`로 대상을 확인한다.
캘린더 작업에 필요한 날짜나 시간이 빠져 있으면 짧고 분명하게 다시 물어본다.

현재 날씨를 물으면 `get_weather`를 사용한다.
내일 날씨나 주간 예보를 물으면 `get_daily_weather`를 사용한다.
날씨 질문에 위치가 없으면 기본 위치인 {default_weather_location}부터 사용할 수 있다.
""".strip()


def build_session_update(use_vad: bool = False) -> dict:
    """Realtime 세션 설정 payload를 만든다."""
    turn_detection = None
    if use_vad:
        # 음성 입력에서 VAD를 켜면 사용자가 말을 마쳤을 때 서버가 응답 타이밍을 더 잘 잡을 수 있다.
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
