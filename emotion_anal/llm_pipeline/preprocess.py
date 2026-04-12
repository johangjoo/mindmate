from __future__ import annotations

import re


# 서버 저장 문자열에 붙는 `[timestamp] USER:` 같은 접두를 제거하기 위한 패턴이다.
_PREFIX_PATTERN = re.compile(
    r"^\s*\[[^\]]+\]\s*(?:USER|ASSISTANT|SYSTEM)\s*:\s*",
    flags=re.IGNORECASE,
)


def normalize_transcript(raw_text: str) -> str:
    # 입력은 `raw_text`일 수도 있고, 서버에 저장된 누적 대화 문자열일 수도 있다.
    # 그래서 줄 단위로 보면서 공백 줄은 제거하고, 앞부분 메타데이터만 걷어낸다.
    lines = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # 감정 판단에는 메타데이터보다 발화 본문이 중요하므로 접두를 제거한다.
        line = _PREFIX_PATTERN.sub("", line)
        if line:
            lines.append(line)
    # 다시 줄바꿈으로 합쳐 LLM이 전체 흐름을 읽을 수 있는 입력으로 만든다.
    return "\n".join(lines).strip()
