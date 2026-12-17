"""Conservative routing for a single spoken interview question number."""
import re
import unicodedata


def _readings():
    numbers = {}
    for units, ten in ((" 일 이 삼 사 오 육 칠 팔 구", "십"),
                       (" 一 二 三 四 五 六 七 八 九", "十"),
                       (" いち に さん よん ご ろく なな はち きゅう", "じゅう"),
                       (" 이치 니 산 욘 고 로쿠 나나 하치 큐", "주")):
        digits = units.split(" ")
        for n in range(1, 100):
            t, u = divmod(n, 10)
            word = (digits[t] if t > 1 else "") + (ten if t else "") + digits[u]
            numbers[word] = n
            if ten == "주":
                for spelling in (word, word.replace("주", "쥬")):
                    if spelling != "주":  # 주방 is an ordinary noun.
                        numbers[spelling + "방"] = numbers[spelling + "반"] = n
    numbers.update({"이찌방": 1, "しち": 7, "し": 4, "く": 9})
    ones = " 한 두 세 네 다섯 여섯 일곱 여덟 아홉".split(" ")
    tens = " 열 스물 서른 마흔 쉰 예순 일흔 여든 아흔".split(" ")
    for n in range(1, 100):
        word = {1: "첫", 20: "스무"}.get(n, tens[n // 10] + ones[n % 10])
        numbers[word + "번째"] = n
    return numbers


_NUMBERS = _readings()
# Prefer the longest complete number so the final に in じゅうに belongs to 12.
_SPOKEN = "|".join(sorted(_NUMBERS, key=len, reverse=True))
_REQUEST = re.compile(
    r"(?:그럼[,、]?)?(?:일본어로?|한국어로?)?"
    r"(?:(?:pdf|문서|자료|질문지)(?:에서|의|에있는|の)?)?"
    r"(?:(?:모의)?면접|面接の?)?(?:질문|문항|문제|質問|設問|question|q\.?)?"
    r"(?:번호|番号|number|no\.?)?(?:제|第|#)?"
    rf"(?P<num>[0-9]{{1,3}}|{_SPOKEN})(?P<label>번째|번|番目|番|ばん|問目|問)?"
    r"(?:으로|로|을|를|의|만|の|を|で)?[,、]?"
    r"(?:다시|일본어로?|한국어로?|면접|질문|문항|문제|원문|내용|그대로|을|를|의|좀|"
    r"日本語|で|の|質問文?|問題|原文|を){0,8}"
    r"(?:(?:읽어|찾아|말해|알려|해|내)?(?:줘|주세요|봐|줄래요?)|할게요?|부탁해요?|부탁할게요?|부탁드립니다|입니다|이요|요|"
    r"読んでください|教えてください|お願いします|ください|です)?"
)


def requested_question(text: str) -> int | None:
    """Leave ambiguous numbers, ordinary speech and multi-item queries to normal search."""
    text = unicodedata.normalize("NFKC", text).lower().strip(" \t\r\n.。?!…,、\"'“”‘’「」")
    if re.search(r"[0-9]\s+[0-9]", text):
        return None
    compact = "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in text if not c.isspace())
    match = _REQUEST.fullmatch(compact)
    if not match:
        return None
    num = match["num"]
    if num.isdecimal():
        return int(num) or None
    if num == "이" and "이번" in text and compact != "이번":
        return None  # 이번 질문 usually means "this question", unlike 이 번 질문.
    if len(num) == 1 and "가" <= num <= "힣" and num != "십" and not match["label"]:
        return None
    return _NUMBERS[num]
