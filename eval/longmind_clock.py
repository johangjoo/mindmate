"""Virtual time for isolated, single-threaded LongMindMemEval workers only.

Never use this adapter in a running API server. Python patches are process-local;
each condition must run in its own worker. SQL defaults and explicit SQL clocks
both use the same instant. No production tables or sequences are created here.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import date, datetime, time
import re
from unittest.mock import patch
from zoneinfo import ZoneInfo

from psycopg import sql

SEOUL = ZoneInfo("Asia/Seoul")
# Skip SQL strings, identifiers, comments and dollar-quoted bodies before clocks.
TOKENS = re.compile(
    r"(?P<quoted>'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\n]*|/\*[\s\S]*?\*/|"
    r"(?P<dollar>\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$)[\s\S]*?(?P=dollar))"
    r"|(?P<today>\bCURRENT_DATE\b)|(?P<now>\bNOW\s*\(\s*\)|\bCURRENT_TIMESTAMP\b)",
    re.IGNORECASE,
)


def at_session_date(day: date) -> datetime:
    """20:00 is an evaluation clock, not an asserted utterance/event time."""
    return datetime.combine(day, time(20), SEOUL)


def clock_sql(query: str, instant: datetime) -> str:
    if not isinstance(query, str):
        raise TypeError("Clock adapter only accepts code-owned SQL strings")
    if instant.tzinfo is None:
        raise ValueError("Use a timezone-aware virtual instant")
    local = instant.astimezone(SEOUL)

    def replace(match):
        if match.group("quoted") is not None:
            return match.group(0)
        if match.group("today") is not None:
            return f"DATE '{local.date().isoformat()}'"
        return f"TIMESTAMPTZ '{local.isoformat()}'"

    return TOKENS.sub(replace, query)


class _DateMeta(type):
    def __instancecheck__(cls, value):
        return isinstance(value, date)


class _DatetimeMeta(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


@contextmanager
def python_clock(instant: datetime):
    """Freeze all currently used Python memory clocks; restore even on failure."""
    from server import memory, memory_lifecycle, memory_policy, character_memory, future_tasks
    if instant.tzinfo is None:
        raise ValueError("Use a timezone-aware virtual instant")
    local = instant.astimezone(SEOUL)

    class FrozenDate(date, metaclass=_DateMeta):
        @classmethod
        def today(cls):
            return local.date()

    class FrozenDatetime(datetime, metaclass=_DatetimeMeta):
        @classmethod
        def now(cls, tz=None):
            return local.astimezone(tz) if tz else local.replace(tzinfo=None)

    with ExitStack() as stack:
        for module in (memory_lifecycle, memory, character_memory):
            stack.enter_context(patch.object(module, "server_today", lambda: local.date()))
        stack.enter_context(patch.object(memory_policy, "date", FrozenDate))
        for module in (memory_lifecycle, memory_policy, memory, future_tasks):
            stack.enter_context(patch.object(module, "datetime", FrozenDatetime))
        yield


class ClockConnection:
    """Restricted wrapper for an already-isolated evaluation connection.

    Missing experiment tables must never fall back to public production tables.
    Set search_path to the run schema only (plus pg_catalog). The pgvector
    operator is explicitly qualified below so public is unnecessary.
    """
    def __init__(self, conn, schema: str, instant: datetime):
        if not re.fullmatch(r"lmme_run_[a-z0-9_]+", schema):
            raise ValueError("Expected a dedicated lmme_run_ schema")
        if instant.tzinfo is None:
            raise ValueError("Use a timezone-aware virtual instant")
        self._conn, self.schema, self.instant = conn, schema, instant
        conn.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(sql.Identifier(schema)))
        conn.execute("SET LOCAL timezone TO 'Asia/Seoul'")
        # Also covers INSERT defaults; missing virtual time must fail, not use NOW.
        conn.execute("SELECT set_config('longmindmemeval.virtual_now', %s, true)", (instant.isoformat(),))

    def execute(self, query, params=None):
        rendered = clock_sql(query, self.instant)
        # These are trusted production queries, not arbitrary user SQL.
        rendered = rendered.replace(" <=> ", " OPERATOR(public.<=>) ")
        return self._conn.execute(rendered, params)


def prepare_clock_defaults(conn, schema: str):
    """Set temporal defaults only on tables already created in a run schema."""
    if not re.fullmatch(r"lmme_run_[a-z0-9_]+", schema):
        raise ValueError("Expected a dedicated lmme_run_ schema")
    rows = conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema=%s AND column_name IN ('created_at','updated_at') "
        "AND data_type='timestamp with time zone'", (schema,),
    ).fetchall()
    for row in rows:
        table, column = (row["table_name"], row["column_name"]) if isinstance(row, dict) else row
        conn.execute(sql.SQL(
            "ALTER TABLE {}.{} ALTER COLUMN {} SET DEFAULT "
            "(current_setting('longmindmemeval.virtual_now')::timestamptz)"
        ).format(sql.Identifier(schema), sql.Identifier(table), sql.Identifier(column)))


def fresh_shared_pack(conn, user_id: str):
    """Rebuild once per state/date, then reuse the frozen text for all questions.

    Do not call per question: production rebuilds update selection counters.
    Character/health/episode evaluation overrides are configured separately.
    """
    from server.character_memory import rebuild_memory_section_cache, section_char_limit
    return rebuild_memory_section_cache(
        conn, user_id=user_id, section_key="shared", memory_limit=0,
        max_section_chars=section_char_limit(12000), log_decisions=False,
    )
