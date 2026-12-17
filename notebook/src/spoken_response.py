from __future__ import annotations

import re
from korean_numbers import normalize_korean_numbers


SPOKEN_TTS_INSTRUCTIONS = """
[외부 TTS 음성 출력 최우선 규칙]
이 세션의 사용자에게 보이는 답변은 화면용 글이 아니라 그대로 음성으로 합성된다.
답변 언어 설정과 이번 번역 요청을 유지하며 소리 내어 듣기 편한 구어체로 답한다.
날짜, 시각, 분수, 전화번호, 순번은 해당 답변 언어와 문맥에 맞게 읽는다.
한국어로 말할 때만 3개는 세 개, 30분은 삼십 분처럼 쓴다.
일상 반응과 간단한 답변은 짧게 한다. 설명의 길이는 사용자의 요청에 맞추고, 필요한 내용을 생략하거나 같은 안내 문구를 반복하지 않는다.
마크다운, 제목, 글머리표, 번호 목록, 표, 역할 이름 접두사, 괄호, 콜론, 슬래시를 출력하지 않는다.
추천은 가장 적합한 것부터 말하고, 비교를 요청하면 필요한 선택지를 함께 설명한다. 선택 확인 질문은 필요한 경우에만 한다.
절차는 말로 따라가기 쉽게 설명한다. 사용자가 함께 진행하길 원하면 한 단계씩, 전체 방법을 원하면 끝까지 설명한다.
문장은 TTS가 자연스럽게 읽을 수 있도록 일반적인 쉼표, 마침표, 물음표만 사용한다.
"[요리사]", "[학습도우미]" 같은 역할 표시는 음성 답변에 절대 포함하지 않는다.
""".strip()


_ROLE_PREFIX = re.compile(r"^\s*\[[^\]\r\n]{1,30}\]\s*")
_LINE_PREFIX = re.compile(r"(?m)^\s*(?:#{1,6}\s*|[-*•]+\s+|\d+\s*\)\s*|\d+\s*\.\s+)")
_MULTISPACE = re.compile(r"[ \t]+")
_MULTI_STOP = re.compile(r"(?:\s*\.\s*){2,}")


def add_spoken_tts_instructions(instructions: str) -> str:
    return f"{instructions.rstrip()}\n\n{SPOKEN_TTS_INSTRUCTIONS}"


def spoken_language(text: str, preferred: str) -> str:
    """Pick a synthesis language for this utterance only, never a saved preference."""
    if preferred not in ("ko", "ja", "en", "zh", "auto"):
        raise ValueError("invalid response language")
    if preferred == "auto":
        return "auto"
    hangul = bool(re.search(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", text))
    kana = bool(re.search(r"[ぁ-ヿｦ-ﾟ]", text))
    han = bool(re.search(r"[㐀-䶿一-鿿]", text))
    if hangul and (kana or han):
        return "auto"
    if hangul:
        return "ko"
    if kana:
        return "ja"
    if han:
        return preferred if preferred in ("zh", "ja") else "auto"
    if re.search(r"[a-zA-Z]", text):
        return "en"
    return preferred


def prepare_spoken_tts_text(text: str, response_language: str = "ko") -> str:
    """읽기 어려운 표기를 정리하되 답변 내용은 길이로 잘라내지 않는다."""
    cleaned = _ROLE_PREFIX.sub("", text.strip())
    cleaned = _LINE_PREFIX.sub("", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    if response_language != "ko":
        return _MULTISPACE.sub(" ", cleaned.replace("\n", " ")).strip()
    cleaned = normalize_korean_numbers(cleaned)
    cleaned = cleaned.replace("(", ", ").replace(")", "")
    cleaned = cleaned.replace(":", ", ").replace("/", " 또는 ")
    cleaned = cleaned.replace(";", ". ")
    cleaned = re.sub(r"\s*\r?\n+\s*", ". ", cleaned)
    cleaned = _MULTISPACE.sub(" ", cleaned)
    cleaned = _MULTI_STOP.sub(". ", cleaned).strip(" .")

    return cleaned


def split_spoken_tts_text(text: str, max_chars: int = 180) -> list[str]:
    """합성 요청 크기만 제한한다. 문장 경계를 우선하며 모든 내용을 보존한다."""
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    chunks: list[str] = []
    remaining = text.strip()
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        boundaries = list(re.finditer(r"[。！？]|[.!?](?=\s|$)", window))
        end = boundaries[-1].end() if boundaries else window.rfind(" ")
        if end <= 0:
            end = max_chars
        chunks.append(remaining[:end].strip())
        remaining = remaining[end:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks
