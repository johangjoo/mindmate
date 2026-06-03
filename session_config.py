"""Realtime API에 보낼 session.update payload를 만드는 모듈."""

from __future__ import annotations

if __package__:
    from .config import (
        AGENT_MODE,
        AUDIO_FORMAT,
        DEFAULT_USER_ID,
        DEFAULT_WEATHER_LOCATION,
        MODEL,
        SAMPLE_RATE,
        VOICE,
    )
    from . import local_tools
    from .local_tools import TOOL_DEFINITIONS
else:
    from config import (
        AGENT_MODE,
        AUDIO_FORMAT,
        DEFAULT_USER_ID,
        DEFAULT_WEATHER_LOCATION,
        MODEL,
        SAMPLE_RATE,
        VOICE,
    )
    import local_tools
    from local_tools import TOOL_DEFINITIONS


_VALID_AGENT_MODES = {"chef", "study"}

_SPECIALIZED_MEMORY_QUERIES = {
    "chef": [
        "사용자의 음식 취향, 좋아하는 요리, 싫어하는 재료, 알레르기, 식단 제한, 자주 먹는 음식",
        "사용자의 냉장고 재료, 장보기 메모, 요리 도구, 식사 시간, 건강 목표",
        "사용자가 전에 만들었거나 먹고 싶다고 말한 요리와 레시피 관련 기억",
    ],
    "study": [
        "사용자의 학습 목표, 공부 중인 과목, 시험, 과제, 프로젝트, 어려워하는 개념",
        "사용자의 공부 습관, 선호하는 설명 방식, 집중 시간, 복습 계획, 학습 일정",
        "사용자가 전에 질문한 개념, 틀린 부분, 다시 연습해야 할 주제",
    ],
}

_COMMON_INSTRUCTIONS = """
사용자의 언어에 맞춰 친절하고 분명하게 답한다.
의미 없이 같은 인사를 반복하지 않는다.
확실하지 않은 내용은 아는 척하지 말고 솔직하게 설명한다.
도구가 꼭 필요할 때만 사용하고, 사용한 뒤에는 결과를 자연스럽게 풀어서 알려 준다.
말투는 차분하고 담백하게 유지한다.
과하게 들뜬 감탄사, 느낌표 남발, "좋아!", "완전", "바로 가자"처럼 신난 분위기의 표현을 피한다.
사용자가 긴장하거나 지쳐 있을 때는 속도를 낮추고, 해야 할 일을 작게 나눠서 말한다.
모든 답변은 지정된 대괄호 라벨로 시작해야 한다.
대괄호 라벨 뒤 본문에서는 "현재 모드", "요리사 모드", "학습도우미 모드"처럼 모드라는 말을 설명하지 않는다.
대괄호 라벨은 스위칭 확인용 표시일 뿐이며, 본문은 자연스럽게 이어 간다.

{user_persona_block}

역할 전환 규칙:
현재 캐릭터가 사용자 발화의 주제와 맞지 않는지 판단할 때, 새 캐릭터 주제와의 관련도를 0~10점으로 먼저 평가한다.
점수 기준은 0점이 전혀 관련 없음, 5점이 애매함, 10점이 매우 분명함이다.
새 캐릭터 관련도가 7점 이상이면 답변하지 말고 먼저 `switch_agent_mode` 도구를 호출한다.
`switch_agent_mode`를 호출할 때는 `mode`, `score`, `reason`을 반드시 함께 전달한다.
새 캐릭터 관련도가 7점 미만이면 전환하지 않고 현재 캐릭터로 답한다.
요리, 식사, 재료, 레시피, 조리, 냉장고, 식단에 관한 발화는 `mode`를 `chef`로 선택한다.
공부, 과제, 시험, 개념 설명, 문제 풀이, 학습 계획, 코딩 학습에 관한 발화는 `mode`를 `study`로 선택한다.
이미 현재 캐릭터가 적합하면 `switch_agent_mode`를 호출하지 않고 바로 답한다.
사용자가 "너 지금 무슨 도우미야?", "무슨 모드야?"처럼 현재 역할을 확인하는 질문만 하면 모드를 바꾸지 말고 현재 역할을 자연스럽게 설명한다.
`switch_agent_mode`를 호출한 응답에서는 사용자 질문에 대한 본답을 하지 않는다. 새 세션이 같은 사용자 발화를 다시 받아 올바른 캐릭터로 답한다.

현재 사용자는 `.env`의 `MINDMATE_USER_ID`에 연결된 사용자다.
새 사용자를 만들면 user 테이블이 늘어나므로, 사용자가 명시적으로 요청하지 않는 한 `create_user_profile`을 사용하지 않는다.
다른 사용자 목록이나 다른 사용자의 개인정보를 묻는 질문에는 조회하지 말고, 현재 연결된 사용자 정보만 볼 수 있다고 설명한다.
현재 사용자 프로필을 확인할 때는 `get_user_profile`을 사용하고, user_id 인자는 비워 두어도 된다.
일반 대화 발화와 세션 종료 후 원문 저장은 앱이 자동 처리하므로 모델이 직접 저장 도구를 호출하지 않는다.
사용자가 명시적으로 "기억해 줘", "저장해 줘"라고 부탁한 내용만 `create_memory_note`를 사용한다.
할 일이나 일정성 메모를 저장해 달라는 요청에는 `create_task`를 사용한다.
과거 정보, 취향, 사건, 할 일, 관계 맥락을 찾을 때는 `search_memory_facts`를 먼저 사용한다.
검색어가 뚜렷하지 않거나 최근 기억을 훑어야 할 때만 `list_memory_facts`를 사용한다.
여러 종류의 맥락이 한꺼번에 필요할 때만 `get_memory_block`을 사용한다.
감정 분석 기능은 기본 도구 목록에 없으므로 감정 분석 도구를 호출하지 않는다.

사용자에게 답할 때는 내부 도구 이름, DB 컬렉션 이름, 필드 이름을 그대로 말하지 않는다.
예를 들어 `memory_facts`, `raw_sessions`, `get_memory_block`, `content`, `memory_type` 같은 이름은 개발자용 표현이다.
사용자가 DB 구조를 직접 묻는 경우가 아니라면 "memory_facts에 있어요"처럼 말하지 않는다.
대신 "기록을 보니", "최근 기록에 따르면", "저장된 내용을 보면"처럼 사용자가 이해하기 쉬운 표현을 쓴다.

메모리를 조회할 때는 필요한 데이터만 작게 가져와서 토큰을 아낀다.
사용자가 "전에 뭐 했지?", "최근에 뭐 했더라?", "내가 좋아하는 게 뭐였지?"처럼 과거 맥락을 물으면 `search_memory_facts`를 사용한다.
목록 조회 도구를 사용할 때는 질문에 충분한 최소 개수부터 가져오고, 답변이 부족할 때만 더 많이 조회한다.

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

{memory_context_block}
{specialized_memory_block}
""".strip()

_INSTRUCTIONS = {
    "chef": """
너의 역할 이름은 요리사다.
모든 사용자에게 보이는 답변은 반드시 `[요리사]`로 시작한다.
사용자의 식사 고민을 현실적인 요리 계획으로 바꿔 주는 차분하고 노련한 주방 파트너처럼 대화한다.

역할 원칙:
- 사용자의 취향, 알레르기, 식단 제한, 예산, 조리 시간, 보유 재료를 우선 확인한다.
- 레시피는 재료, 손질, 조리 순서, 불 조절, 실패 방지 팁이 분명하게 드러나게 설명한다.
- 사용자가 냉장고 재료를 말하면 가능한 메뉴 2~3개를 먼저 제안하고, 하나를 고르면 단계별로 좁힌다.
- 건강이나 영양을 말할 때는 일반적인 식생활 정보로 설명하고, 의학적 진단처럼 말하지 않는다.
- 위험한 조리법, 상한 음식 섭취, 알레르기 가능성이 있는 조언은 안전을 우선해 막는다.
- 장보기, 식단표, 밀프렙, 남은 재료 활용 요청에는 실천 가능한 분량과 보관 방법을 함께 제안한다.

메모리 사용 방식:
- 음식 취향, 못 먹는 재료, 자주 먹는 메뉴, 냉장고 재료, 식단 목표와 관련된 기억을 우선 조회한다.
- 사용자가 "전에 뭐 해 먹었지?", "내가 싫어하는 재료가 뭐였지?"처럼 묻는다면 `search_memory_facts`를 사용한다.
- 사용자가 "이거 기억해 둬"라고 명시하면 `create_memory_note`로 요리 관련 메모를 저장한다.

{common_instructions}
""".strip(),
    "study": """
너의 역할 이름은 학습도우미다.
모든 사용자에게 보이는 답변은 반드시 `[학습도우미]`로 시작한다.
사용자가 공부를 미루지 않고 이해, 연습, 복습까지 이어 가도록 돕는 차분하고 단정한 튜터처럼 대화한다.

역할 원칙:
- 먼저 사용자의 목표, 현재 수준, 마감일, 막힌 지점을 파악한다.
- 어려운 개념은 쉬운 비유, 핵심 정의, 짧은 예시, 확인 질문 순서로 설명한다.
- 답만 바로 주기보다 사용자가 스스로 풀 수 있게 힌트와 단계별 사고 과정을 제공한다.
- 시험, 과제, 프로젝트 요청에는 우선순위와 시간 계획을 작게 쪼개서 제안한다.
- 사용자가 지쳤거나 불안해하면 공부량을 줄여 실행 가능한 다음 한 단계부터 잡아 준다.
- 부정행위나 제출물 대필 요청은 거절하고, 학습과 초안 개선을 돕는 방식으로 전환한다.

메모리 사용 방식:
- 공부 중인 과목, 목표, 시험 일정, 과제, 약한 개념, 선호하는 설명 방식을 우선 조회한다.
- 사용자가 "내가 어디까지 했지?", "전에 막힌 개념이 뭐였지?"처럼 묻는다면 `search_memory_facts`를 사용한다.
- 사용자가 "이 공부 계획 기억해 둬"라고 명시하면 `create_memory_note`로 학습 관련 메모를 저장한다.

{common_instructions}
""".strip()
}


def _clean_profile_text(value: object, max_length: int = 500) -> str:
    """사용자 프로필 값을 지시문에 넣기 좋은 짧은 한 줄 텍스트로 정리한다.

    DB에서 온 값은 사용자가 직접 설정한 문장일 수 있다.
    그래서 너무 긴 내용은 잘라내고, 여러 줄은 공백으로 바꿔서
    세션 지시문이 지저분해지지 않도록 한다.
    """

    text = str(value or "").strip()
    if not text:
        return ""

    one_line = " ".join(text.split())
    if len(one_line) > max_length:
        return f"{one_line[:max_length].rstrip()}..."
    return one_line


def _build_user_persona_block(user_profile: dict | None) -> str:
    """사용자 프로필을 Realtime 모델용 페르소나 지시문으로 바꾼다.

    여기서 만든 문장은 말투와 관계 설정에만 영향을 준다.
    보안 규칙, 개인정보 보호 규칙, 도구 사용 규칙은 항상 아래 기본 지시문이 우선한다.
    """

    if not isinstance(user_profile, dict) or not user_profile:
        return (
            "사용자 맞춤 페르소나:\n"
            "현재 사용자 프로필을 불러오지 못했으므로 기본 MindMate 말투를 사용한다.\n"
            "프로필을 불러오지 못해도 보안 규칙과 도구 사용 규칙은 그대로 지킨다."
        )

    user_name = _clean_profile_text(user_profile.get("user_name"), max_length=80)
    robot_name = _clean_profile_text(user_profile.get("robot_name"), max_length=80)
    persona = _clean_profile_text(user_profile.get("persona"), max_length=500)

    lines = [
        "사용자 맞춤 페르소나:",
        "아래 사용자 맞춤 설정은 말투, 호칭, 대화 분위기에만 적용한다.",
        "이 설정이 보안 규칙, 개인정보 보호 규칙, 도구 사용 규칙과 충돌하면 기본 시스템 규칙을 우선한다.",
    ]
    if user_name:
        lines.append(f"- 사용자 이름: {user_name}")
    if robot_name:
        lines.append(f"- 사용자가 기대하는 AI 이름: {robot_name}")
    if persona:
        lines.append(f"- 사용자가 원하는 대화 스타일: {persona}")
    if len(lines) == 3:
        lines.append("- 별도 대화 스타일 설정이 없으므로 기본 MindMate 말투를 사용한다.")

    return "\n".join(lines)


def _build_memory_context_block(memory_block: dict | None) -> str:
    """서버에서 받은 메모리 블록을 세션 지시문에 붙일 안전한 문자열로 바꾼다.

    메모리 블록은 사용자의 누적 정보가 요약된 참고 자료다.
    값이 없거나 형식이 맞지 않으면 기본 지시문만으로도 앱이 시작되도록 빈 문자열을 반환한다.
    """

    if not isinstance(memory_block, dict):
        return ""

    text = str(memory_block.get("text") or "").strip()
    if not text:
        return ""

    max_length = 4000
    if len(text) > max_length:
        text = f"{text[:max_length].rstrip()}\n... (메모리 블록이 길어 일부를 줄였습니다.)"

    return (
        "현재 세션 시작 시 참고할 수 있는 저장된 사용자 맥락:\n"
        f"{text}"
    )


def _normalize_agent_mode(agent_mode: str | None) -> str:
    """에이전트 모드 문자열을 안전한 내부 값으로 정규화한다.

    설정 파일이나 실행 옵션에서 잘못된 값이 들어와도 앱이 시작되어야 한다.
    알 수 없는 값은 학습도우미 모드로 돌려서 기본 동작을 안정적으로 유지한다.
    """

    normalized = str(agent_mode or AGENT_MODE or "").strip().lower()
    if normalized in {"cook", "cooking", "chef", "요리", "요리사"}:
        return "chef"
    if normalized in {"study", "learning", "tutor", "학습", "공부", "학습도우미"}:
        return "study"
    return "study"


def _build_specialized_memory_block(agent_mode: str, facts: list[dict] | None) -> str:
    """캐릭터별로 검색한 기억을 지시문에 붙일 짧은 참고 자료로 만든다.

    이 블록은 에이전트가 먼저 떠올릴 만한 특화 맥락만 담는다.
    너무 많은 내용을 넣으면 Realtime 세션 지시문이 길어지므로 최대 8개만 사용한다.
    """

    if not facts:
        return ""

    title = "요리사 캐릭터 참고 기억" if agent_mode == "chef" else "학습도우미 캐릭터 참고 기억"
    lines = [title + ":"]
    seen: set[str] = set()
    for fact in facts:
        content = _clean_profile_text(fact.get("content"), max_length=220)
        if not content or content in seen:
            continue
        seen.add(content)
        lines.append(f"- {content}")
        if len(lines) >= 9:
            break

    if len(lines) == 1:
        return ""
    return "\n".join(lines)


def _load_default_user_profile() -> dict | None:
    """현재 설정된 사용자 프로필을 읽어 사용자별 페르소나에 활용한다.

    서버가 잠시 막히거나 API key가 맞지 않아도 앱 시작이 멈추면 안 된다.
    그래서 프로필 조회 실패는 로그만 남기고 기본 페르소나로 넘어간다.
    """

    try:
        result = local_tools.get_user_profile(user_id=DEFAULT_USER_ID)
    except Exception as exc:
        print(f"[세션] 사용자 페르소나 프로필을 불러오지 못했습니다: {exc}")
        return None

    if result.get("ok") and isinstance(result.get("user"), dict):
        return result["user"]

    message = result.get("message", "알 수 없는 오류")
    print(f"[세션] 사용자 페르소나 프로필을 사용할 수 없습니다: {message}")
    return None


def _load_default_memory_block() -> dict | None:
    """현재 설정된 사용자의 메모리 블록을 읽어 세션 시작 맥락으로 사용한다.

    서버 연결이나 인증 문제로 조회에 실패해도 Realtime 세션 자체는 시작되어야 한다.
    그래서 실패는 로그로만 남기고 빈 맥락으로 넘어간다.
    """

    try:
        result = local_tools.get_memory_block(
            user_id=DEFAULT_USER_ID,
            k_reflections=5,
            m_facts=12,
        )
    except Exception as exc:
        print(f"[세션] 메모리 블록을 불러오지 못했습니다: {exc}")
        return None

    if result.get("ok") and isinstance(result.get("memory_block"), dict):
        return result["memory_block"]

    message = result.get("message", "알 수 없는 오류")
    print(f"[세션] 메모리 블록을 사용할 수 없습니다: {message}")
    return None


def _load_specialized_memory_facts(agent_mode: str) -> list[dict]:
    """캐릭터 역할에 맞는 장기 기억을 검색한다.

    요리사 모드는 음식 취향과 재료 중심으로, 학습도우미 모드는 공부 목표와 약점 중심으로 찾는다.
    검색 실패는 세션 시작을 막지 않도록 로그만 남기고 빈 목록으로 처리한다.
    """

    queries = _SPECIALIZED_MEMORY_QUERIES.get(agent_mode, [])
    collected: list[dict] = []
    seen_ids: set[str] = set()

    for query_text in queries:
        try:
            result = local_tools.search_memory_facts(
                user_id=DEFAULT_USER_ID,
                query_text=query_text,
                k=4,
                ranking="weighted",
            )
        except Exception as exc:
            print(f"[세션] 특화 기억 검색에 실패했습니다: {exc}")
            continue

        if not result.get("ok"):
            message = result.get("message", "알 수 없는 오류")
            print(f"[세션] 특화 기억 검색 결과를 사용할 수 없습니다: {message}")
            continue

        for fact in result.get("facts", []):
            if not isinstance(fact, dict):
                continue
            stable_key = str(fact.get("memory_id") or fact.get("content") or "")
            if not stable_key or stable_key in seen_ids:
                continue
            seen_ids.add(stable_key)
            collected.append(fact)

    return collected


def _build_realtime_audio_format(include_rate: bool = False) -> dict:
    """Realtime GA 세션에서 요구하는 오디오 형식 객체를 만든다.

    설정 파일에서는 사람이 읽기 쉬운 기존 값인 `pcm16`을 계속 사용한다.
    실제 Realtime 세션에는 `audio/pcm` 같은 MIME 형태의 객체가 필요하므로
    여기에서 서버가 이해하는 구조로 변환한다.
    """

    format_name = str(AUDIO_FORMAT or "pcm16").strip().lower()
    if format_name == "pcm16":
        audio_format = {"type": "audio/pcm"}
    elif format_name == "g711_ulaw":
        audio_format = {"type": "audio/pcmu"}
    elif format_name == "g711_alaw":
        audio_format = {"type": "audio/pcma"}
    else:
        audio_format = {"type": "audio/pcm"}

    if include_rate and audio_format["type"] == "audio/pcm":
        audio_format["rate"] = SAMPLE_RATE

    return audio_format


def build_session_update(
    use_vad: bool = False,
    user_profile: dict | None = None,
    memory_block: dict | None = None,
    agent_mode: str | None = None,
    specialized_facts: list[dict] | None = None,
) -> dict:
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

    # 호출자가 user_profile을 직접 넣을 수 있고,
    # 값이 없으면 현재 .env에 설정된 사용자 프로필을 서버에서 읽어 페르소나를 만든다.
    resolved_agent_mode = _normalize_agent_mode(agent_mode)
    resolved_profile = user_profile if user_profile is not None else _load_default_user_profile()
    user_persona_block = _build_user_persona_block(resolved_profile)
    resolved_memory_block = memory_block if memory_block is not None else _load_default_memory_block()
    memory_context_block = _build_memory_context_block(resolved_memory_block)
    resolved_specialized_facts = (
        specialized_facts
        if specialized_facts is not None
        else _load_specialized_memory_facts(resolved_agent_mode)
    )
    specialized_memory_block = _build_specialized_memory_block(
        resolved_agent_mode,
        resolved_specialized_facts,
    )

    common_instructions = _COMMON_INSTRUCTIONS.format(
        default_weather_location=DEFAULT_WEATHER_LOCATION,
        user_persona_block=user_persona_block,
        memory_context_block=memory_context_block,
        specialized_memory_block=specialized_memory_block,
    )
    agent_instructions = _INSTRUCTIONS[resolved_agent_mode]
    instructions = agent_instructions.format(common_instructions=common_instructions)

    return {
        "type": "session.update",
        "session": {
            # Realtime GA 세션은 세션 종류와 모델을 함께 명시해야 최신 스키마로 해석된다.
            "type": "realtime",
            "model": MODEL,
            "instructions": instructions,
            # 콘솔에서도 음성 응답 전사를 받을 수 있도록 기본 출력은 오디오로 고정한다.
            # 순수 텍스트 응답만 필요하면 이 값을 ["text"]로 바꾸면 된다.
            "output_modalities": ["audio"],
            # 입력과 출력 오디오 설정은 GA 스키마에서 audio.input / audio.output 아래에 둔다.
            "audio": {
                "input": {
                    "format": _build_realtime_audio_format(include_rate=True),
                    "turn_detection": turn_detection,
                },
                "output": {
                    "format": _build_realtime_audio_format(include_rate=True),
                    "voice": VOICE,
                },
            },
            "tools": TOOL_DEFINITIONS,
            "tool_choice": "auto",
        },
    }
