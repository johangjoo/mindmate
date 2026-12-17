"""Korean readings for ordinary numbers in spoken Korean responses.

Identifiers and dotted versions are left alone. Context-sensitive readings
(addresses, fractions, ordinal labels, etc.) should be written out by the LLM.
"""
from __future__ import annotations

import re

_DIGITS = "영일이삼사오육칠팔구"
_GROUPS = ("", "만", "억", "조", "경")
_NATIVE_ONES = ("", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉")
_NATIVE_TENS = ("", "열", "스물", "서른", "마흔", "쉰", "예순", "일흔", "여든", "아흔")
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])([+-]?)([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?(?![A-Za-z0-9_]|\.[0-9])")
_COUNTER = re.compile(r"\s*(시간|개월|마리|개|명|살|잔|병|장|권|시|월|년|일|분|초|원|도)(?=$|[\s,.!?~]|[은는이가을를에의로만도씩쯤정전후부까와과나밖중동짜다])")
_NATIVE_COUNTERS = {"시간", "마리", "개", "명", "살", "잔", "병", "장", "권", "시"}


def read_korean_integer(digits: str) -> str:
    digits = digits.replace(",", "")
    if len(digits) > 20 or (len(digits) > 1 and digits.startswith("0")):
        return "".join("공" if d == "0" else _DIGITS[int(d)] for d in digits)
    value = int(digits)
    if value == 0:
        return "영"
    result = []
    group_index = 0
    while value:
        value, group = divmod(value, 10000)
        if group:
            if group == 1 and group_index == 1:
                spoken = ""  # 10,000 -> 만, rather than 일만
            else:
                spoken = ""
                for power, unit in ((1000, "천"), (100, "백"), (10, "십"), (1, "")):
                    digit, group = divmod(group, power)
                    if digit:
                        spoken += ("" if digit == 1 and power > 1 else _DIGITS[digit]) + unit
            result.append(spoken + _GROUPS[group_index])
        group_index += 1
    return "".join(reversed(result))


def normalize_korean_numbers(text: str) -> str:
    # Spell unit abbreviations before the number matcher protects identifiers.
    for symbol, spoken in (("kg", "킬로그램"), ("mL", "밀리리터"), ("ml", "밀리리터"), ("cm", "센티미터"), ("mm", "밀리미터"), ("km", "킬로미터"), ("g", "그램"), ("%", "퍼센트")):
        text = re.sub(r"(?<=[0-9])\s*" + re.escape(symbol) + r"(?![A-Za-z])", spoken, text)

    def replace(match: re.Match[str]) -> str:
        sign, integer, fraction = match.groups()
        value = int(integer.replace(",", "")) if len(integer) <= 20 else None
        suffix = _COUNTER.match(text, match.end())
        counter = suffix.group(1) if suffix else ""
        if fraction is not None:
            spoken = read_korean_integer(integer) + "점" + "".join(_DIGITS[int(d)] for d in fraction)
        elif counter == "월" and value in {6, 10}:
            spoken = "유" if value == 6 else "시"
        elif counter in _NATIVE_COUNTERS and value is not None and 1 <= value < 100 and not integer.startswith("0"):
            spoken = "스무" if value == 20 else _NATIVE_TENS[value // 10] + _NATIVE_ONES[value % 10]
        else:
            spoken = read_korean_integer(integer)
        return {"-": "마이너스 ", "+": "플러스 ", "": ""}[sign] + spoken

    return _NUMBER.sub(replace, text)
