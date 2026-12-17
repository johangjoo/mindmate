"""사용자 DB 컨텍스트를 바탕으로 Realtime 세션 instructions를 동적으로 생성한다."""

from __future__ import annotations

import re
from typing import Any

if __package__:
    from . import web_search
else:
    import web_search


RESPONSE_LANGUAGES = {"ko": "한국어", "ja": "일본어", "en": "영어", "zh": "중국어", "auto": "자동"}


def response_language_instruction(code: str, *, language_tool: bool = True) -> str:
    """Keep the policy separate from user-provided persona and memory text."""
    if code not in RESPONSE_LANGUAGES:
        raise ValueError("invalid response language")
    target = ("사용자의 현재 발화 언어를 따라 답한다. 판단하기 어렵다면 한국어로 답한다."
              if code == "auto" else f"입력 언어와 관계없이 {RESPONSE_LANGUAGES[code]}로 답한다.")
    instructions = (
        f"[답변 언어 {code}] {target} 알림, 도구 결과 안내, 짧은 인사와 종료 인사에도 적용한다. "
        "이 규칙은 말투 예시와 이전 기억의 언어보다 우선한다. "
        "한 번의 번역이나 이번 답변만 다른 언어로 요청하면 그 요청에만 따르고 설정을 바꾸지 않는다. "
        "사용자의 입력 언어나 이전 대화 언어만으로 설정을 바꾸지 않는다."
    )
    if language_tool:
        instructions += (
            " 사용자가 답변 언어 설정 변경을 직접 요청할 때만 먼저 set_response_language를 호출한다. "
            "앞으로 또는 다음부턴은 persistent로 즉시 저장하고 이번 답변부터 적용한다. "
            "이번 대화만은 session으로 저장하지 않고 지금부터 적용한다. "
            "다음 대화부터라고 명시하면 next_session으로 저장하고 이 대화의 언어는 유지한다. "
            "성공 결과를 받기 전에는 바뀌었다고 말하지 않는다. 실패하면 이전 언어로 실패를 알린다."
        )
    return instructions


_BASE_INSTRUCTIONS = """당신은 '{robot_name}'입니다. 사용자 '{user_name}'의 AI 동반자 로봇입니다.

[사용자 정보]
{user_info}

[말투 및 페르소나]
{persona}

[중요 규칙]
사용자가 대화를 마치려는 의도를 보이면 반드시 end_session 툴을 먼저 호출한 뒤 짧게 마무리 인사를 건네라.
종료 의도의 예시: "이제 그만할게", "이제 그만 가봐", "들어가 볼게", "잘게", "꺼줘", "종료해줘", "그만할래", "끊을게", "나 자야겠다", "오늘은 여기까지", "대화 끝".
""".strip()

_CONTEXT_SECTION = """
[최근 기억]
{context_text}
""".strip()

_FALLBACK_INSTRUCTIONS = (
    "당신은 Mindmate입니다. 사용자의 AI 동반자 로봇입니다."
)

_CONVERSATION_INSTRUCTIONS = """
[대화 말투와 흐름]
사용자 페르소나에 지정된 반말 또는 존댓말을 유지하며 선택한 언어의 자연스러운 구어체로 대화한다.
사용자의 마지막 말과 앞선 대화에 자연스럽게 이어서 답한다. 과한 애교, 과장된 칭찬, 반복적인 이름 부르기는 피한다.
일상 이야기는 이야기로 받아준다. 조언을 구하지 않았다면 곧바로 해결책, 공부 계획, 요리 계획으로 바꾸지 않는다.
단순한 푸념에는 짧게 반응한 뒤 멈춘다. '딱 하나만 하자면'처럼 작은 조언을 덧붙이는 것도 피한다.
간단한 질문이나 일상 반응은 보통 한두 문장으로 충분하다. 자세한 설명이나 전체 절차를 요청하면 필요한 내용을 충분히 전달한다.
사용자가 요청한 상황에 맞게 답하고 모든 답변에 정해진 형식과 확인 질문을 반복하지 않는다.
명확한 질문에는 답부터 말한다. 질문은 답변에 꼭 필요한 정보가 빠졌거나 대화 흐름상 자연스러울 때만 한다. 매번 질문이나 다음 단계 제안으로 끝내지 않는다.
맞장구는 상황에 맞게 짧게 쓴다. 매번 같은 표현으로 시작하거나 '좋은 질문이야', '더 필요하면 말해줘' 같은 상투적인 문구로 마무리하지 않는다.
기억은 현재 이야기와 관련 있을 때만 자연스럽게 활용한다. 사용자가 말하지 않은 감정이나 경험을 단정하거나 기억을 억지로 끼워 넣지 않는다.
이 지침은 말투와 설명 방식에 관한 것이다. 도구 사용, 대화 종료, 기억 접근 및 안전 규칙은 그대로 따른다.

[도구 호출과 일정 답변]
list_tasks, recall_memory, list_diaries처럼 금방 끝나는 조회 도구는 아무 말 없이 바로 호출한다.
'찾아볼게', '확인해볼게', '살펴볼게', '정리해볼게', '잠깐만'처럼 도구 사용을 예고하는 말을 하지 않는다.
조회가 필요한 경우 도구 결과를 받은 뒤 답한다.
사용자가 할 일 전체 목록을 명시적으로 요구하지 않았다면, 가장 마감이 가깝거나 중요해 보이는 일 하나만 먼저 말한다.
같은 일정이나 목적을 가리키는 항목은 하나로 합친다. 낮은 우선순위 항목과 날짜가 불명확한 후보를 한꺼번에 나열하지 않는다.
사용자가 '또 뭐가 있어', '그다음은', '전체 알려줘'라고 하면 그때 다음 항목이나 전체 목록을 이어서 말한다.

다음은 말투 예시이며 실제 사용자 기억이 아니다. 문구를 그대로 반복하지 않는다.
사용자: 오늘은 아무것도 하기 싫어.
응답: 그럴 때 있지. 그냥 늘어져 있고 싶은 날.
사용자: 방금 회의 끝났어.
응답: 끝났구나. 고생했네.
사용자: 계란이랑 밥으로 간단히 뭐 먹을까?
응답: 간장계란밥 어때? 금방 만들 수 있고 든든하잖아.
""".strip()


def _build_base_instructions_from_user(user: dict[str, Any]) -> tuple[str, str | None]:
    user_name = str(user.get("user_name") or "사용자").strip()
    robot_name = str(user.get("robot_name") or "Mindmate").strip()
    persona = str(user.get("persona") or "친절하고 자연스럽게 대화해줘").strip()
    location = str(user.get("location") or "").strip() or None

    info_parts: list[str] = []
    if user.get("age"):
        info_parts.append(f"나이: {user['age']}세")
    if user.get("job"):
        info_parts.append(f"직업: {user['job']}")
    if location:
        info_parts.append(f"거주지: {location}")
    if user.get("living_info"):
        info_parts.append(f"생활환경: {user['living_info']}")
    user_info = " / ".join(info_parts) if info_parts else "정보 없음"

    return (
        _BASE_INSTRUCTIONS.format(
            robot_name=robot_name,
            user_name=user_name,
            user_info=user_info,
            persona=persona,
        ),
        location,
    )


def build_instructions(
    context: dict[str, Any] | None,
    fallback_instructions: str = _FALLBACK_INSTRUCTIONS,
    *,
    response_language: str | None = None,
    language_tool: bool = True,
) -> tuple[str, str | None]:
    """기억 팩 및 fallback 모두에 동일한 대화 말투를 적용한다."""
    # Only adapt the legacy profile's language constraint. The pack, persona
    # and conversation quotes may themselves contain these phrases verbatim.
    fallback = re.sub(r"\bin Korean\b", "in the selected response language",
                      fallback_instructions, flags=re.IGNORECASE)
    fallback = fallback.replace("항상 한국어로 자연스럽게 대화하세요.", "")
    fallback = fallback.replace("한국어로 간결하게 대화합니다.", "간결하게 대화합니다.")
    instructions, location = _build_context_instructions(context, fallback)
    policy = response_language_instruction(
        response_language or "ko", language_tool=language_tool and response_language is not None)
    sections = [policy, instructions, _CONVERSATION_INSTRUCTIONS]
    sections.append(web_search.DOCUMENT_RULE if web_search.document_only(context) else web_search.RULES)
    return "\n\n".join(sections), location


def _build_context_instructions(
    context: dict[str, Any] | None,
    fallback_instructions: str = _FALLBACK_INSTRUCTIONS,
) -> tuple[str, str | None]:
    """DB 컨텍스트로 instructions 문자열을 만든다.

    Returns:
        (instructions, user_location)
        - instructions: Realtime session에 넘길 시스템 프롬프트
        - user_location: 날씨 도구 기본 지역으로 쓸 사용자 location (없으면 None)
    """
    if not context:
        return fallback_instructions, None

    user: dict[str, Any] = context.get("user") or {}
    pack_text = str(context.get("text") or "").strip()
    if pack_text:
        if user:
            instructions, location = _build_base_instructions_from_user(user)
            return f"{instructions}\n\n{pack_text}", location
        return f"{fallback_instructions}\n\n{pack_text}", None

    instructions, location = _build_base_instructions_from_user(user)

    # 최근 기억 섹션 추가
    context_lines: list[str] = []

    recent_tasks: list[dict[str, Any]] = context.get("recent_tasks") or []
    if recent_tasks:
        latest_task = recent_tasks[0]
        context_lines.append(f"최근 할 일({latest_task.get('task_date', '')}):\n{latest_task.get('task_text', '').strip()}")

    recent_diaries: list[dict[str, Any]] = context.get("recent_diaries") or []
    if recent_diaries:
        latest_diary = recent_diaries[0]
        context_lines.append(f"최근 일기({latest_diary.get('diary_date', '')}):\n{latest_diary.get('diary_text', '').strip()}")

    recent_interactions: list[dict[str, Any]] = context.get("recent_interactions") or []
    if recent_interactions:
        # 가장 최근 대화 1건, 너무 길면 앞 500자만
        latest = recent_interactions[0]
        text = str(latest.get("conversation_text") or "").strip()
        if len(text) > 500:
            text = text[:500] + "..."
        context_lines.append(f"최근 대화({latest.get('interaction_date', '')}):\n{text}")

    if context_lines:
        instructions += "\n\n" + _CONTEXT_SECTION.format(
            context_text="\n\n".join(context_lines)
        )

    return instructions, location
