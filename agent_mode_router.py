"""MindMate 에이전트 모드 이름을 안전하게 정리하는 모듈."""

from __future__ import annotations


VALID_AGENT_MODES = {"chef", "study"}


def normalize_agent_mode(agent_mode: str | None) -> str:
    """외부에서 들어온 모드 이름을 내부에서 쓰는 안전한 값으로 정리한다.

    설정 파일이나 실행 옵션에는 `cook`, `요리사`, `tutor`처럼 같은 뜻의 다른
    표현이 들어올 수 있다. 여기서 모두 `chef` 또는 `study`로 맞춰 두면
    나머지 코드가 예외적인 문자열을 따로 신경 쓰지 않아도 된다.
    """
    normalized = str(agent_mode or "").strip().lower()
    if normalized in VALID_AGENT_MODES:
        return normalized
    if normalized in {"chef", "cook", "cooking", "요리", "요리사"}:
        return "chef"
    if normalized in {"study", "learning", "tutor", "공부", "학습", "학습도우미"}:
        return "study"
    return "study"
