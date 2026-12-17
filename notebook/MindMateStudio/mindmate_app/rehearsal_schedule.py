"""One local reminder per recording take. Only mobile settings are read remotely."""
from datetime import datetime, timedelta, timezone
import re
from secrets import randbits
from uuid import uuid4
from zoneinfo import ZoneInfo

from proactive.pi_runtime import PiProactiveRuntime
from proactive.policy import allowed, aware, candidate, reminder_text


class RehearsalSchedule:
    """Shared across camera and automatic reminder toggles, replaced on reset."""

    def __init__(self, now, *, title='보고서 제출', due='13:00', wall_clock=None):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 150 or '\x00' in title:
            raise ValueError('Invalid rehearsal title')
        if not isinstance(due, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', due):
            raise ValueError('Invalid rehearsal deadline')
        self.now = now
        self.wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
        start = aware(now()).astimezone(ZoneInfo('Asia/Seoul'))
        deadline = start.replace(hour=int(due[:2]), minute=int(due[3:]), second=0, microsecond=0)
        if deadline <= start:
            deadline += timedelta(days=1)
        # Unique even if two takes start at exactly the same rehearsal time.
        self.row = dict(task_id=-1, revision=randbits(52), title=title.strip(),
                        due_date=deadline.date().isoformat(), due_time=due, timezone='Asia/Seoul',
                        scheduled_at=deadline.isoformat(), status='pending')
        self._delivery = None
        self._status = None

    @property
    def attempted(self):
        return self._delivery is not None

    @property
    def completed(self):
        """Reminder playback completed; this says nothing about task completion."""
        return self._status == 'completed'

    def client(self, real_api):
        return _LocalCompanion(self, real_api)


class _LocalCompanion:
    """No account tasks, device registration, claims or receipts leave this object."""

    def __init__(self, schedule, real_api):
        self.schedule = schedule
        self._api = real_api
        self._settings = None

    async def snapshot(self, *, include_followups=True):
        self._settings = None
        # Runtime.refresh adds the elapsed request time to server_time. Anchor
        # both clocks before awaiting the request to avoid counting it twice.
        real = aware(self.schedule.wall_clock())
        simulated = aware(self.schedule.now())
        settings = dict(await self._api.call('/proactive-settings'))
        if type(settings.get('settings_version')) is not int or type(settings.get('enabled')) is not bool:
            raise ValueError('Invalid reminder settings')
        allowed(settings, real)
        self._settings = settings
        task = None if self.schedule.completed else candidate(self.schedule.row, simulated)
        if task:
            # The real clock enforces mobile time windows and pause_until.
            # Project only the task's validity interval onto that clock.
            for key in ('reminder_start_at', 'expires_at'):
                task[key] = (real + (aware(task[key]) - simulated)).isoformat()
            task['attempted'] = self.schedule.attempted
        return dict(server_time=real.isoformat(), settings=settings,
                    candidates=[task] if task else [])

    async def heartbeat(self, version):
        # Deliberately do not claim the phone's current robot registration.
        if not self._settings or version != self._settings['settings_version']:
            raise ValueError('Settings changed')

    def _check(self):
        if not self._settings or not allowed(self._settings, aware(self.schedule.wall_clock())):
            raise ValueError('Outside reminder window')
        task = candidate(self.schedule.row, aware(self.schedule.now()))
        if not task:
            raise ValueError('Expired rehearsal reminder')
        return task

    async def claim(self, task, version):
        item = self._check()
        if (self.schedule.attempted or version != self._settings['settings_version']
                or any(task.get(k) != item[k] for k in ('task_id', 'version', 'kind'))):
            raise ValueError('Stale or previously claimed rehearsal reminder')
        self.schedule._delivery = uuid4().hex
        self.schedule._status = 'preparing'
        return dict(delivery_id=self.schedule._delivery)

    async def outcome(self, delivery_id, status, reason=None):
        if not delivery_id or delivery_id != self.schedule._delivery:
            raise ValueError('Unknown rehearsal delivery')
        current = self.schedule._status
        transitions = {'preparing': {'playing', 'interrupted', 'failed', 'unknown', 'expired', 'deferred'},
                       'playing': {'completed', 'interrupted', 'failed', 'unknown'}}
        if current != status and status not in transitions.get(current, ()):
            raise ValueError('Invalid rehearsal outcome')
        if status == 'playing':
            self._check()
        self.schedule._status = status
        return dict(delivery_id=delivery_id, status=status)


class RehearsalRuntime(PiProactiveRuntime):
    def text(self, offer):
        # Relative days use the scene clock even across actual midnight.
        return reminder_text(offer.task, self.api.schedule.now())
