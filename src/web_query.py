"""Conservative preflight for a short, public-topic query. No session data here."""
import re
import unicodedata


# Both the voice client and the authenticated API run the same check. This
# catches common identifiers; it cannot infer the sensitivity of every name.
_PRIVATE = re.compile(
    r"@|://|www\.|[\\/]|(?:\w+[.])+(?:com|org|net|co\.kr|kr|io|me|ai)\b"
    r"|\b(?:sk[-_]|mk_|bearer\s|api[-_ ]?key|password|passwd|secret|token\b)"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b|(?:\d[\s().-]*){9}"
    r"|[a-z0-9_-]{28,}|[가-힣]+(?:로|길)\s*\d+(?:번길|\s|$|-)|\d+\s*동\s*\d+\s*호"
    r"|비밀\s*번호|주민\s*번호|주민등록|전화\s*번호|연락처|개인\s*정보|계좌\s*번호|집\s*주소"
    r"|(?:^|\s)(?:내가|내|나의|저의|우리|제|우리집|내일정|내이름|내주소|나랑|저랑)(?:\s|$)"
    r"|(?:대화|문서|채팅)\s*(?:원문|내역|기록)|첨부\s*(?:자료|문서|파일)"
    r"|\b(?:my|mine|our|your|me|personal\s+data|private\s+(?:record|file|chat))\b"
    r"|私の|私たちの|我的|我们的",
    re.IGNORECASE,
)


def is_public_query(query: object) -> bool:
    if not isinstance(query, str) or not 2 <= len(query) <= 160:
        return False
    value = unicodedata.normalize("NFKC", query)
    return (
        2 <= len(value.strip()) <= 160
        and value.isprintable()
        and any(c.isalpha() for c in value)
        and not _PRIVATE.search(value)
    )
