from __future__ import annotations

import re


# 서버 저장 문자열에서 발화 역할과 본문을 분리하기 위한 패턴이다.
_ROLE_LINE_PATTERN = re.compile(
    r"^\s*\[[^\]]+\]\s*(USER|ASSISTANT|SYSTEM)\s*:\s*(.*)$",
    flags=re.IGNORECASE,
)


def normalize_transcript(raw_text: str) -> str:
    # 입력은 `raw_text`일 수도 있고, 서버에 저장된 누적 대화 문자열일 수도 있다.
    # 그래서 줄 단위로 보면서 공백 줄은 제거하고, 서버 저장 형식이면 사용자 발화만 남긴다.
    lines = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        role_match = _ROLE_LINE_PATTERN.match(line)
        if role_match:
            role = role_match.group(1).upper()
            content = role_match.group(2).strip()
            if role != "USER" or not content:
                continue
            lines.append(content)
            continue

        lines.append(line)
    # 다시 줄바꿈으로 합쳐 LLM이 전체 흐름을 읽을 수 있는 입력으로 만든다.
    return "\n".join(lines).strip()
