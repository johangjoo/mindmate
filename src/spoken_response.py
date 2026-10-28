from __future__ import annotations

import re
from korean_numbers import normalize_korean_numbers


SPOKEN_TTS_INSTRUCTIONS = """
[외부 TTS 음성 출력 최우선 규칙]
이 세션의 사용자에게 보이는 답변은 화면용 글이 아니라 그대로 음성으로 합성된다.
항상 짧고 자연스러운 한국어 구어체로 답한다.
숫자는 아라비아 숫자나 영어가 아니라 문맥에 맞는 한국어 발음으로 풀어 쓴다.
예: 2026년은 이천이십육년, 3개는 세 개, 30분은 삼십 분, 3.5는 삼 점 오라고 쓴다.
날짜, 시각, 분수, 전화번호, 순번도 의미에 맞게 한국어 말로 풀어 쓴다.
첫 답변은 핵심만 두세 문장으로 말하고, 자세한 절차나 추가 선택지는 사용자가 요청할 때 이어서 말한다.
마크다운, 제목, 글머리표, 번호 목록, 표, 역할 이름 접두사, 괄호, 콜론, 슬래시를 출력하지 않는다.
여러 선택지를 한 번에 길게 나열하지 말고 가장 적합한 한 가지를 먼저 권한 뒤 사용자의 선택을 묻는다.
요리법이나 단계 설명도 한 번에 최대 두 단계만 말하고 다음 단계를 들을지 묻는다.
문장은 TTS가 자연스럽게 읽을 수 있도록 일반적인 쉼표, 마침표, 물음표만 사용한다.
"[요리사]", "[학습도우미]" 같은 역할 표시는 음성 답변에 절대 포함하지 않는다.
""".strip()


_ROLE_PREFIX = re.compile(r"^\s*\[[^\]\r\n]{1,30}\]\s*")
_LINE_PREFIX = re.compile(r"(?m)^\s*(?:#{1,6}\s*|[-*•]+\s+|\d+\s*\)\s*|\d+\s*\.\s+)")
_MULTISPACE = re.compile(r"[ \t]+")
_MULTI_STOP = re.compile(r"(?:\s*\.\s*){2,}")


def add_spoken_tts_instructions(instructions: str) -> str:
    return f"{instructions.rstrip()}\n\n{SPOKEN_TTS_INSTRUCTIONS}"


def prepare_spoken_tts_text(text: str, max_chars: int = 180) -> str:
    cleaned = _ROLE_PREFIX.sub("", text.strip())
    cleaned = _LINE_PREFIX.sub("", cleaned)
    cleaned = normalize_korean_numbers(cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = cleaned.replace("(", ", ").replace(")", "")
    cleaned = cleaned.replace(":", ", ").replace("/", " 또는 ")
    cleaned = cleaned.replace(";", ". ")
    cleaned = re.sub(r"\s*\r?\n+\s*", ". ", cleaned)
    cleaned = _MULTISPACE.sub(" ", cleaned)
    cleaned = _MULTI_STOP.sub(". ", cleaned).strip(" .")

    if len(cleaned) <= max_chars:
        return cleaned

    cutoff = cleaned[:max_chars]
    sentence_end = max(cutoff.rfind("."), cutoff.rfind("?"), cutoff.rfind("!"))
    if sentence_end >= max_chars // 2:
        cutoff = cutoff[: sentence_end + 1]
    else:
        word_end = cutoff.rfind(" ")
        if word_end > 0:
            cutoff = cutoff[:word_end]
        cutoff = cutoff.rstrip(" ,") + "."
    return f"{cutoff.strip()} 더 필요하면 이어서 말해줄게."
