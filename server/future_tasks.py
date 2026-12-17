"""Future plans extracted alongside facts; this module does not deliver alarms."""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from server.memory_lifecycle import SERVER_TIMEZONE
from server.task_language import EN_DATE


FUTURE_TASK_RULES = """
추가로 알람 준비용 future_tasks 배열을 같은 JSON 객체에 출력한다.
최종 출력: {"facts": [...], "future_tasks": [...]}.
facts 규칙은 그대로 유지하고, 장기기억에서는 제외한 일회성 미래 계획도 future_tasks에는 남긴다.
- 사용자 자신이 하기로 한 미래 할 일, 약속, 마감, 알림 요청만 추출한다.
  AI의 제안만 있는 경우, 가정/질문, 과거 완료, 부정/취소된 계획은 제외한다.
  같은 대화에서 수정한 일정은 최종 내용 하나만 남긴다. 단순 희망/일반 습관은 제외한다.
- 대화 날짜 기준으로 오늘/내일/모레/다음 주/명시한 연월일을 해석한다.
  날짜 또는 달력상의 기간 단서가 없는 계획은 future_tasks에 넣지 않는다.
  '운동할래', '언젠가 여행할래', 날짜 없이 '오후 3시에 할래'는 Task가 아니다.
  이 내용은 기존 facts 규칙에 적합한 경우만 일반 기억으로 남기고 아니면 저장하지 않는다.
  구체적 날짜/요일 없이 '이번 주(까지)'라고 하면 대화 날짜가 속한 주의 일요일 23:59,
  '다음 주(까지)'라고 하면 그 다음 주 일요일 23:59를 마감으로 사용한다. 주 시작은 월요일이다.
  명시한 날짜/요일/시간이 있으면 그 값을 우선하며 time_precision은 실제 저장 시각과 맞춘다.
  그 외 날짜를 확정할 수 없으면 Task에서 제외한다. 임의로 날짜나 연도를 만들지 않는다.
- 명시한 시/분은 24시간 HH:MM으로 보존한다. 오후 3시 30분=15:30/minute,
  오전 9시=09:00/hour, 오후 3시 반=15:30/minute. 자정=00:00, 정오=12:00.
  시각을 말하지 않았거나 '오후쯤', 오전/오후가 불명확한 '3시'이면 due_time=null.
  날짜만 알면 time_precision=date. 주 단위 기본 마감 23:59는 time_precision=minute.
  발화 시각이 제공되지 않으므로 '10분 뒤'는 요청 처리 시각으로 계산하지 말고 Task에서 제외한다.
- title은 일정 제목이다. 한 발화에 여러 일정이 있으면 각각 분리한다.
- source_turn_index는 아래 번호가 붙은 원 대화의 0부터 시작하는 인덱스다.
  source_quote는 해당 user 발화에서 일정을 증명하는 연속된 원문을 그대로 복사한다.
  날짜/기간 단서도 source_quote에 포함한다. 날짜가 없는 Task를 만들기 위해 단서를 지어내지 않는다.
  한 발화에서 여러 일정을 분리할 때 각 일정에 해당하는 서로 다른 구절을 사용한다.
- 일정이 없으면 future_tasks=[]를 출력한다.
각 future_tasks 항목:
{"title":"발표 준비", "due_date":"2026-09-28", "due_time":"15:30 또는 null",
 "time_precision":"unspecified|date|hour|minute", "source_turn_index":0,
 "source_quote":"내일 오후 3시 30분에 발표 준비할 거야"}
"""

# Calendar evidence only. All matching is against the source, never a model translation.
# A parsed due_date alone must not turn an undated wish into an invented schedule.
_WEEKDAY = (
    r"[월화수목금토일]요일|[月火水木金土日]曜(?:日)?|(?:星期|礼拜|禮拜|周|週)[一二三四五六日天]|"
    r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
)
_CJK_DATE = r"今日|明日|明後日|あした|あさって|きょう|今天|明天|后天|後天|\d{1,2}\s*月\s*\d{1,2}\s*[日号號]"
_DATE_CLUE = re.compile(
    r"오늘|내일|모레|글피|그날|당일|익일|"
    r"(?:이번|다음|다다음)\s*(?:주|달|월)|주말|월말|연말|연초|"
    rf"{_WEEKDAY}|{_CJK_DATE}|{EN_DATE}|今週|来週|(?:本|这|這|下)(?:周|週|星期)|"
    r"\d{1,2}\s*월|\d{1,2}\s*일(?:까지|에|부터|\b)|"
    r"\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[/.-]\d{1,2}|"
    r"(?:\d+|한|두|세|네|일|이|삼)\s*(?:일|주|달|개월)\s*(?:뒤|후)|"
    r"\b(?:today|tomorrow|(?:this|next)\s+week)\b",
    re.IGNORECASE,
)
_WEEK = re.compile(r"(?<!다)(?:이번|다음)\s*주(?!말)|今週|(?<!再)来週|"
                   r"(?<!下)(?:本|这|這|下)(?:周|週|星期)|\b(?:this|next)\s+week\b", re.I)
_SPECIFIC_DAY = re.compile(rf"{_WEEKDAY}|{_CJK_DATE}|{EN_DATE}|\b(?:today|tomorrow)\b|"
                           r"오늘|내일|모레|글피|\d{1,2}\s*[월일]|\d{1,2}[-./]\d{1,2}", re.I)
_FOREIGN_TIME = (
    r"[\d零〇一二两兩三四五六七八九十]{1,3}\s*[時时点點](?!間|长|長)|"
    r"午前|午後|上午|下午|晚上|早上|正午|中午|午夜|凌晨|朝|夕方|"
    r"\b(?:noon|midnight)\b|\d\s*[ap]\.?m\.?(?![a-z])"
)
_SPECIFIC_TIME = re.compile(
    r"\d{1,2}\s*시|\d{1,2}[:：]\d{2}|자정|정오|"
    r"(?:열\s*한|열\s*두|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*시|"
    + _FOREIGN_TIME, re.I
)


class ExtractedTask(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=500)
    due_date: date | None = None
    due_time: time | None = None
    time_precision: Literal["unspecified", "date", "hour", "minute"]
    source_turn_index: int = Field(ge=0, strict=True)
    source_quote: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def validate_precision(self):
        if self.due_time is not None:
            if self.due_time.tzinfo or self.due_time.second or self.due_time.microsecond:
                raise ValueError("Use local time at minute precision")
            if self.time_precision not in {"hour", "minute"}:
                raise ValueError("Time requires hour/minute precision")
            if self.time_precision == "hour" and self.due_time.minute:
                raise ValueError("Hour precision requires minute zero")
        elif self.time_precision != ("date" if self.due_date else "unspecified"):
            raise ValueError("Missing time must not imply an exact alarm")
        return self


class FutureTaskResponse(ExtractedTask):
    revision: int = 0
    task_id: int
    user_id: str
    source_session_id: str | None
    source_turn_index: int | None = Field(ge=0, strict=True)
    source_quote: str | None = Field(min_length=1, max_length=4000)
    character_id: str | None
    timezone: str
    scheduled_at: datetime | None
    needs_clarification: bool
    status: Literal["pending", "completed", "cancelled"]
    created_at: datetime
    updated_at: datetime
    reminder_not_before: datetime | None = None
    delete_after_delivery: bool = False


def normalize_task(candidate: Any, turns: list[dict], *, now: datetime | None = None,
                   session_date: date | None = None) -> dict:
    task = ExtractedTask.model_validate(candidate)
    if task.source_turn_index >= len(turns):
        raise ValueError("Invalid source turn")
    turn = turns[task.source_turn_index]
    if turn.get("role") != "user" or task.source_quote not in turn.get("text", ""):
        raise ValueError("Task must cite an original user utterance")
    if not _DATE_CLUE.search(task.source_quote):
        raise ValueError("Task requires calendar evidence")
    weeks = _WEEK.findall(task.source_quote)
    if weeks and not _SPECIFIC_DAY.search(task.source_quote):
        if session_date is None or len(weeks) != 1:
            raise ValueError("Week deadline requires an unambiguous original session date")
        # Resolve against the original conversation, never the extraction/retry day.
        following = weeks[0].lower().startswith(('다음', '来', '下', 'next'))
        deadline = session_date + timedelta(days=6 - session_date.weekday() + (7 if following else 0))
        if _SPECIFIC_TIME.search(task.source_quote):
            if task.due_time is None:
                raise ValueError("Explicit time must be resolved before storage")
            due_time, precision = task.due_time, task.time_precision
        else:
            due_time, precision = time(23, 59), "minute"
        task = task.model_copy(update={"due_date": deadline, "due_time": due_time, "time_precision": precision})
    if task.due_date is None:
        raise ValueError("Task requires a resolved date")
    tz = ZoneInfo(SERVER_TIMEZONE)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    scheduled_at = None
    if task.due_date and task.due_time is not None:
        local = datetime.combine(task.due_date, task.due_time)
        # Avoid silently choosing an ambiguous/nonexistent DST wall time.
        first, second = local.replace(tzinfo=tz, fold=0), local.replace(tzinfo=tz, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise ValueError("Ambiguous or nonexistent local time")
        scheduled_at = first
    if task.due_date and task.due_date < now.date():
        raise ValueError("Past task")
    if scheduled_at and scheduled_at <= now:
        raise ValueError("Past task time")
    result = task.model_dump()
    result.update(timezone=SERVER_TIMEZONE, scheduled_at=scheduled_at,
                  needs_clarification=scheduled_at is None)
    # Evidence + occurrence, rather than an LLM-rephrased title, identifies a retry.
    # One utterance can describe multiple occurrences on different days/times.
    result["source_key"] = hashlib.sha256(
        f"{task.source_turn_index}:{task.source_quote}:{task.due_date}:{task.due_time}".encode("utf-8")
    ).hexdigest()
    return result


def _deleted_occurrence(conn, user_id: str, session_id: str, task: dict) -> bool:
    """Do not resurrect an old extraction after the user deleted its task.

    A source key survives manual title/date edits. Historical occurrence matching
    also covers a repeated mention in another session, without blocking a new day
    or time merely because it has the same title.
    """
    clock = task['due_time'].strftime('%H:%M') if task.get('due_time') else None
    rows = conn.execute('''SELECT h.task_snapshot FROM task_processing_events h
        WHERE h.user_id=%s
          AND EXISTS (SELECT 1 FROM task_processing_events d
              WHERE d.user_id=h.user_id AND d.task_id=h.task_id AND d.action='deleted')
          AND ((h.task_snapshot->>'source_session_id'=%s AND h.task_snapshot->>'source_key'=%s)
            OR (h.task_snapshot->>'due_date'=%s
                AND left(h.task_snapshot->>'due_time',5) IS NOT DISTINCT FROM %s))''',
        (user_id, session_id, task['source_key'], str(task['due_date']), clock)).fetchall()
    title = re.sub(r'\s+', '', task['title']).casefold()
    for row in rows:
        prior = row['task_snapshot']
        if prior.get('source_session_id') == session_id and prior.get('source_key') == task['source_key']:
            return True
        if re.sub(r'\s+', '', prior.get('title', '')).casefold() == title:
            return True
    return False


def store_future_tasks(conn, user_id: str, session_id: str, character_id: str | None,
                       candidates: list, turns: list[dict], *, now: datetime | None = None,
                       session_date: date | None = None) -> dict:
    saved, skipped = [], 0
    has_task_history = None
    for candidate in candidates:
        try:
            task = normalize_task(candidate, turns, now=now, session_date=session_date)
        except (ValidationError, ValueError, TypeError):
            skipped += 1
            continue
        if has_task_history is None:
            # Older standalone deployments can use this legacy writer before
            # migration 009. Modern deployments serialize with manual deletion.
            has_task_history = conn.execute(
                "SELECT to_regclass('task_processing_events') IS NOT NULL AS present"
            ).fetchone()['present']
            if has_task_history:
                if not conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE', (user_id,)).fetchone():
                    raise ValueError('Unknown task owner')
        if has_task_history and _deleted_occurrence(conn, user_id, session_id, task):
            skipped += 1
            continue
        row = conn.execute(
            """INSERT INTO future_tasks
                (user_id, source_session_id, character_id, title, due_date, due_time,
                 timezone, time_precision, scheduled_at, needs_clarification,
                 source_turn_index, source_quote, source_key)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (user_id, source_session_id, source_key) DO UPDATE SET
                 title=EXCLUDED.title, due_date=EXCLUDED.due_date, due_time=EXCLUDED.due_time,
                 timezone=EXCLUDED.timezone, time_precision=EXCLUDED.time_precision,
                 scheduled_at=EXCLUDED.scheduled_at, needs_clarification=EXCLUDED.needs_clarification,
                 updated_at=NOW()
               WHERE future_tasks.revision = 0 AND future_tasks.status = 'pending'
               RETURNING *""",
            (user_id, session_id, character_id, task["title"], task["due_date"], task["due_time"],
             task["timezone"], task["time_precision"], task["scheduled_at"],
             task["needs_clarification"], task["source_turn_index"], task["source_quote"], task["source_key"]),
        ).fetchone()
        if row is not None:
            saved.append(row)
        else:
            skipped += 1  # Preserve manual edits/completion when the original session is re-extracted.
    return {"tasks": saved, "skipped": skipped}


def list_future_tasks(conn, user_id: str, *, task_date: date | None = None,
                      ready_only: bool = False, character_id: str | None = None,
                      limit: int = 100, offset: int = 0, bucket: str = 'all') -> list[dict]:
    if bucket not in ('all','pending_upcoming','pending_overdue'):
        raise ValueError('Invalid task bucket')
    expired = "(CASE WHEN scheduled_at IS NOT NULL THEN scheduled_at <= NOW() ELSE due_date < (NOW() AT TIME ZONE timezone)::date END)"
    clause = ''
    if bucket!='all':
        clause = ' AND due_date IS NOT NULL AND ' + ('' if bucket=='pending_overdue' else 'NOT ') + expired
    order = 'due_date DESC, due_time DESC, task_id DESC' if bucket=='pending_overdue' else 'due_date NULLS LAST, due_time NULLS LAST, task_id'
    return conn.execute(
        f"""SELECT * FROM future_tasks WHERE user_id = %s AND status = 'pending'
           AND (%s::date IS NULL OR due_date = %s)
           AND (NOT %s OR scheduled_at IS NOT NULL)
           {clause} ORDER BY {order} LIMIT %s OFFSET %s""",
        (user_id, task_date, task_date, ready_only, limit, offset),
    ).fetchall()
