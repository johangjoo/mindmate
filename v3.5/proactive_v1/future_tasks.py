"""JHJ future-tasks 읽기 전용 계약. 작성 날짜나 자연어로 예정 시각을 추측하지 않는다."""
from datetime import date, datetime, time, timedelta
import hashlib
from typing import Any

from .clock import Clock, utc
from .memory import KST
from .models import InterventionCandidate

PRIORITIES = {'high': 5, 'normal': 3, 'low': 1}


def reminder_time(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError('알림 시각은 시간대가 포함된 ISO 날짜·시각이어야 합니다.')
    return utc(datetime.fromisoformat(value.replace('Z', '+00:00')))


def spoken_day(day: date, today: date) -> str:
    """음성으로 읽기 쉬운 날짜. 오늘은 생략하고 내일·모레, 그 뒤는 'M월 D일'로 말한다."""
    offset = (day - today).days
    if offset == 0:
        return ''
    if offset in (1, 2):
        return ('내일 ', '모레 ')[offset - 1]
    return f'{day.month}월 {day.day}일 '


class FutureTaskDetector:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    def detect(self, facts: list[dict[str, Any]]) -> list[InterventionCandidate]:
        candidates = []
        for fact in facts:
            try:
                candidate = self._candidate(fact)
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
            if candidate is not None:
                candidates.append(candidate)
        return candidates

    def _candidate(self, fact: dict[str, Any]) -> InterventionCandidate | None:
        now = utc(self.clock.now())
        if (fact.get('status') != 'pending' or type(fact.get('task_id')) is not int
                or fact['task_id'] <= 0 or fact.get('timezone') != 'Asia/Seoul'):
            return None
        title = fact.get('title')
        if not isinstance(title, str) or not 0 < len(title.strip()) <= 500:
            return None
        day = date.fromisoformat(fact['due_date'])
        today = now.astimezone(KST).date()
        if day < today:
            return None
        start = datetime.combine(day, time(), KST)
        end = start + timedelta(days=1)
        precision = fact.get('time_precision')
        if precision == 'date':
            if (fact.get('due_time') is not None or fact.get('scheduled_at') is not None
                    or fact.get('needs_clarification') is not True):
                return None
            eligible = start
            wording = f'{spoken_day(day, today)}할 일 알림입니다. {title.strip()}'
        elif precision in ('hour', 'minute'):
            if fact.get('needs_clarification') is not False:
                return None
            local_time = time.fromisoformat(fact['due_time'])
            if (local_time.tzinfo is not None or local_time.second or local_time.microsecond
                    or precision == 'hour' and local_time.minute):
                return None
            eligible = utc(datetime.fromisoformat(fact['scheduled_at'].replace('Z', '+00:00')))
            if eligible != datetime.combine(day, local_time, KST):
                return None
            wording = f'{spoken_day(day, today)}{local_time.hour}시 {local_time.minute:02d}분 일정 알림입니다. {title.strip()}'
        else:
            return None
        source = f'future-task:{fact["task_id"]}'
        identity = f'{source}|{title.strip()}|{eligible.isoformat()}|{precision}'
        if fact.get('remind_at') is not None:
            reminder = reminder_time(fact['remind_at'])
            if reminder >= end:
                return None
            if reminder != eligible:
                identity += f'|remind:{reminder.isoformat()}'
            eligible = reminder
        priority = 'normal' if fact.get('priority') is None else fact['priority']
        if not isinstance(priority, str) or priority not in PRIORITIES:
            return None
        key = hashlib.sha256(identity.encode()).hexdigest()
        return InterventionCandidate(key[:32], source, wording, f'서버 future_tasks 예정일 {day}',
                                     PRIORITIES[priority], now, utc(eligible), utc(end), key, deadline_at=utc(end).isoformat())

    def identity_key(self, fact: dict[str, Any]) -> str | None:
        candidates = self.detect([fact])
        return candidates[0].dedup_key if candidates else None


class FutureTaskMemory:
    """pending 전체 목록을 받는다. 미래 일정의 사전 알림도 포함한다."""

    def __init__(self, user_id: str, helper: Any, clock: Clock) -> None:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError('Task 조회에 사용자 ID가 필요합니다.')
        self.user_id, self.helper, self.clock = user_id, helper, clock
        self.fetched_at = None
        self.refreshing = False
        self.active_keys: frozenset[str] = frozenset()
        self.settings = None
        self._settings_snapshot = {}
        self.rows: list[dict[str, Any]] = []

    def invalidate(self) -> None:
        self.fetched_at = None
        self.active_keys = frozenset()

    def retrieve(self) -> list[dict[str, Any]]:
        started = utc(self.clock.now())
        self.refreshing = True
        self.invalidate()
        self.rows = []
        try:
            rows = self.helper.list_future_tasks(self.user_id, ready_only=False, limit=500)
            if not isinstance(rows, list) or len(rows) >= 500 or any(not isinstance(row, dict) for row in rows):
                raise ValueError('incomplete or invalid task snapshot')
            # 기존 fact 완료 문장 추론을 사용하지 않는다. Task의 status만 권위가 있다.
            facts = [dict(row, memory_id=f'future-task:{row.get("task_id")}', content='')
                     for row in rows if row.get('user_id') == self.user_id]
            overrides = self.settings.get_all() if self.settings else {}
            facts = [dict(row, **overrides.get(row.get('task_id'), {})) for row in facts]
            self._settings_snapshot = overrides
            self.rows = facts
            self.active_keys = frozenset(c.dedup_key for c in FutureTaskDetector(self.clock).detect(facts))
            self.fetched_at = started
            return facts
        finally:
            self.refreshing = False

    def fresh(self) -> bool:
        return (not self.refreshing and self.fetched_at is not None
                and (self.settings is None or self._settings_snapshot == self.settings.get_all())
                and 0 <= (utc(self.clock.now()) - self.fetched_at).total_seconds() <= 60)

    def mark_completed(self, memory_id: str, response: str) -> bool:
        # 해당 서버 계약에는 완료 수정 API가 없다. 알림 전달은 작업 완료가 아니다.
        return False
