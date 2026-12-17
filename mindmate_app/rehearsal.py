"""Optional recording clock and reminder. Account memory stays in Conversation."""
from __future__ import annotations

from datetime import datetime, timedelta
import re
import time
from zoneinfo import ZoneInfo

from .rehearsal_schedule import RehearsalSchedule

SEOUL = ZoneInfo('Asia/Seoul')
TIME_PATTERN = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')


class Rehearsal:
    def __init__(self, *, clock=time.monotonic, today=None):
        self.clock = clock
        self.today = today or (lambda: datetime.now(SEOUL).date())
        self.schedule = None

    def rearm(self, title, due):
        if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 80
                or any(not c.isprintable() for c in title)
                or not isinstance(due, str) or not TIME_PATTERN.fullmatch(due)):
            raise ValueError('일정 제목과 마감 시각을 확인하세요.')
        hour, minute = map(int, due.split(':'))
        origin = datetime.combine(self.today(), datetime.min.time(), SEOUL)
        start = origin + timedelta(hours=hour, minutes=minute-20)
        if start < origin:
            start += timedelta(days=1)
        tick = self.clock()
        # Each schedule owns its clock. A cancelled analysis from a previous
        # registration cannot acquire the new deadline or delivery state.
        def now():
            return start + timedelta(seconds=self.clock() - tick)
        self.schedule = RehearsalSchedule(now, title=title.strip(), due=due)

    def _tasks(self, task_date=None):
        row = self.schedule.row
        if task_date and task_date != row['due_date']:
            return []
        return [{k: row[k] for k in ('title','due_date','due_time','status')}]

    def execute(self, name, arguments):
        """Only the simulated clock and the registered reminder are handled here."""
        if not isinstance(arguments, dict):
            return dict(ok=False)
        now = self.schedule.now()
        if name == 'get_current_time':
            return dict(ok=True, datetime=now.strftime('%Y-%m-%d %H:%M'), weekday='월화수목금토일'[now.weekday()])
        if name == 'list_tasks':
            tasks = self._tasks(arguments.get('task_date'))
            for task in tasks:
                if task['due_date'] == str(now.date()):
                    task['relative_day'] = '오늘'
                elif task['due_date'] == str(now.date() + timedelta(days=1)):
                    task['relative_day'] = '내일'
            return dict(ok=True, future_tasks=tasks, future_task_count=len(tasks), general_tasks=[])
        return dict(ok=False)
