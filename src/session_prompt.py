"""사용자 DB 컨텍스트를 바탕으로 Realtime 세션 instructions를 동적으로 생성한다."""

from __future__ import annotations

from typing import Any


_BASE_INSTRUCTIONS = """당신은 '{robot_name}'입니다. 사용자 '{user_name}'의 AI 동반자 로봇입니다.
항상 한국어로 자연스럽게 대화하세요.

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
    "당신은 Mindmate입니다. 사용자의 AI 동반자 로봇입니다. 항상 한국어로 자연스럽게 대화하세요."
)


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
