"""Fetch account wake aliases and merge them with local Korean ASR phrases."""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote


def _valid_aliases(values) -> bool:
    return (isinstance(values, (list, tuple)) and len(values) <= 8
            and all(isinstance(s, str) and re.fullmatch(r"[가-힣]{2,13}", s) for s in values))


async def fetch_wake_profile(config) -> tuple[object, tuple[str, ...]]:
    """Keep name and aliases in one account snapshot. Raise on a failed refresh."""
    import httpx

    user_id = config.memory_user_id
    base = config.memory_server_url.rstrip("/") + "/users/" + quote(user_id, safe="")
    headers = {"X-API-Key": config.memory_api_key}
    async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
        response = await client.post(base + "/wake-phrases/sync", headers=headers)
        legacy = response.status_code in (404, 405)
        if legacy:
            response = await client.get(base + "/profile", headers=headers)
        response.raise_for_status()
        data = response.json()
    if (not isinstance(data, dict) or data.get("user_id") != user_id
            or config.memory_user_id != user_id or "robot_name" not in data
            or (data["robot_name"] is not None and not isinstance(data["robot_name"], str))):
        raise ValueError("Invalid account profile")
    if legacy:
        return data["robot_name"], ()
    status = data.get("status")
    aliases = data.get("aliases")
    if (status not in ("ready", "pending", "unsupported", "unavailable")
            or not isinstance(aliases, list) or not _valid_aliases(aliases)
            or (status != "ready" and aliases)):
        raise ValueError("Invalid wake profile")
    return data["robot_name"], tuple(aliases)


def compact_phrase(value: str) -> str:
    """ASR may put spaces inside a name; compare all whitespace equally."""
    return "".join(unicodedata.normalize("NFC", value).split())


def _name(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 80:
        return None
    name = unicodedata.normalize("NFC", value).strip()
    if not name or any(not ("가" <= c <= "힣" or unicodedata.category(c) == "Zs") for c in name):
        return None
    syllables = compact_phrase(name)
    return name if 2 <= len(syllables) <= 12 else None


def _unique(values) -> tuple[str, ...]:
    result, seen = [], set()
    for value in values:
        # A database name can be 80 characters including spaces; 아/야 adds one.
        if not isinstance(value, str) or not 1 <= len(value) <= 81:
            continue
        phrase = unicodedata.normalize("NFC", value).strip()
        if not phrase or any(unicodedata.category(c).startswith("C") for c in phrase):
            continue
        key = compact_phrase(phrase)
        if key and key not in seen:
            seen.add(key)
            result.append(phrase)
            if len(result) == 64:
                break
    return tuple(result)


def robot_wake_phrases(name: object, fallback: tuple[str, ...],
                       aliases: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Return a spoken label first, then matching aliases, with safe fallback.

    Supported names contain 2–12 Korean syllables, optionally separated by
    spaces. The supplied name's spacing is retained in the spoken label. Names
    outside this range do not change the database: only wake matching falls
    back. Only the default name keeps the local fallback aliases.
    """
    legacy = _unique(fallback[:64]) if isinstance(fallback, (tuple, list)) else ()
    valid = _name(name)
    if valid is None:
        return _unique(("마인드메이트야", *legacy))
    compact = compact_phrase(valid)
    suffix = "아" if (ord(compact[-1]) - ord("가")) % 28 else "야"
    if compact != "마인드메이트":
        legacy = ()
    extra = aliases if _valid_aliases(aliases) else ()
    return _unique((valid + suffix, valid, *legacy, *extra))
