"""Read explicit question labels without treating the question number as a page."""
import re
import unicodedata


def _readings():
    numbers = {}
    for digits, ten in ((" 일 이 삼 사 오 육 칠 팔 구", "십"),
                        (" 一 二 三 四 五 六 七 八 九", "十"),
                        (" いち に さん よん ご ろく なな はち きゅう", "じゅう"),
                        (" 이치 니 산 욘 고 로쿠 나나 하치 큐", "주")):
        units = digits.split(" ")
        for n in range(1, 100):
            t, u = divmod(n, 10)
            prefix = (units[t] if t > 1 else "") + (ten if t else "")
            numbers[prefix + units[u]] = n
    numbers.update({"첫": 1, "두": 2, "세": 3, "네": 4, "이찌": 1})
    return numbers


_READINGS = _readings()
_REQUEST = re.compile(
    r"(?:pdf|자료|면접관?|문서|질문지?|문항|번호|모의면접|"
    r"面接|質問|問題|番号|設問|の|question|number|no|q|제|第|#){0,10}"
    r"(?P<num>\d{1,3}|[一二三四五六七八九十]+|[가-힣ぁ-ゖ]+?)"
    r"(?:번째|번|番目|番|ばん|방|반|問目|問)?"
    r"(?:의|을|를|면접|일본어|질문|문항|문제|내용|원문|해|줘|주세요|말해줘|읽어줘|"
    r"で|の|を|に|お願い(?:します)?|ください|下さい|です|質問文?|問題|面接|設問|原文|日本語|教えて|question){0,10}"
)


def question_number(query):
    normalized = unicodedata.normalize("NFKC", query).lower()
    # Treat katakana and hiragana readings alike. Match the entire request:
    # 一番大切なこと and 1쪽 are ordinary semantic/page queries.
    normalized = "".join(chr(ord(c)-96) if "ァ" <= c <= "ヶ" else c for c in normalized)
    compact = re.sub(r"""[\s.,、。?!'"“”‘’「」:()\[\]]""", "", normalized)
    match = _REQUEST.fullmatch(compact)
    if not match:
        return None
    value = match["num"]
    if value.isdecimal():
        return int(value)
    if value in {"첫", "두", "세", "네"} and "번째" not in compact:
        return None
    return _READINGS.get(value)


# Anchor headings on their own line so a reference ("6 번 질문에만 ...")
# in an answer cannot be mistaken for the question itself.
_HEADING = re.compile(
    r"^(?:([0-9０-９]{1,3}) *번 *질문|(?:질문|質問|Q) *([0-9０-９]{1,3})|"
    r"第? *([0-9０-９]{1,3}) *問) *(?:[·:：.-].*)?$", re.I)
_ANSWER = re.compile(r"^(?:[\d·,、 /-]+ *(?:번|番)? *)?(?:통합 *)?(?:답변|정답|해설|回答|解答|解説)(?:$|[\s:：])")
_RUBY = re.compile(r"[ぁ-ゖー ]+")


def _excerpt(header, body):
    # The PDF text layer can put standalone furigana above each line of
    # Japanese. Keep the full sentence, not a second reading of its kanji.
    lines = [header]
    for i, line in enumerate(body):
        if (i + 1 < len(body) and _RUBY.fullmatch(line)
                and re.search(r"[一-龯]", body[i+1])):
            continue
        lines.append(line)
    return "\n".join(lines)[:1000]


def numbered_results(rows, query):
    """None delegates to semantic search. [] means this question is missing."""
    wanted = question_number(query)
    if wanted is None:
        return None
    found = {}
    numbered = False
    for row in rows:
        lines = [s.strip() for s in row["text"].splitlines() if s.strip()]
        for i, line in enumerate(lines):
            heading = _HEADING.fullmatch(line)
            if not heading:
                continue
            numbered = True
            if int(next(v for v in heading.groups() if v)) != wanted:
                continue
            body = []
            for part in lines[i+1:]:
                if _HEADING.fullmatch(part) or _ANSWER.match(part):
                    break
                body.append(part)
            if not body:
                continue
            text = _excerpt(line, body)
            key = (row["name"], row["page"])
            # Overlapping chunks may contain the same heading twice.
            if key not in found or len(found[key]["excerpt"]) < len(text):
                found[key] = dict(name=key[0], page=key[1], excerpt=text)
    return list(found.values())[:4] if numbered else None
