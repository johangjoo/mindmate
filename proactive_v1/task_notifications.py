"""V1/V2 공통 Task 알림 정책과 명시적인 로컬 알림 설정."""
import hashlib
from typing import Any

from .companion import CompanionPolicy, LevelPolicy, Preferences
from .future_tasks import FutureTaskDetector, FutureTaskMemory, PRIORITIES, reminder_time
from .models import InterventionCandidate


def task_identity(user_id: str) -> str:
    return hashlib.sha256(user_id.encode()).hexdigest()[:12]


def task_database(user_id: str) -> str:
    # 기존 V1의 전달 이력을 그대로 사용한다. 두 버전에서 같은 경로를 연다.
    return f'runtime/rule-v1-{task_identity(user_id)}.sqlite3'


class TaskReminderSettings:
    def __init__(self, store, user_id: str) -> None:
        self.store, self.user_id = store, user_id
        with store.transaction():
            store.connection.execute('''CREATE TABLE IF NOT EXISTS task_reminder_settings (
                user_id TEXT NOT NULL, task_id INTEGER NOT NULL, priority TEXT, remind_at TEXT,
                PRIMARY KEY(user_id, task_id))''')

    def get_all(self) -> dict[int, dict[str, str]]:
        with self.store.lock:
            rows = self.store.connection.execute('SELECT * FROM task_reminder_settings WHERE user_id=?',
                                                 (self.user_id,)).fetchall()
            return {row['task_id']: {key: row[key] for key in ('priority', 'remind_at') if row[key] is not None}
                    for row in rows}

    def update(self, task_id: int, field: str, value: str) -> None:
        if type(task_id) is not int or not 0 < task_id < 2**63:
            raise ValueError('Task ID는 양의 정수여야 합니다.')
        if field == 'priority':
            if value not in PRIORITIES:
                raise ValueError('중요도는 high, normal, low 중 하나입니다.')
        elif field == 'remind_at':
            value = reminder_time(value).isoformat()
        else:
            raise ValueError('지원하지 않는 Task 설정입니다.')
        with self.store.transaction():
            self.store.connection.execute(f'''INSERT INTO task_reminder_settings(user_id,task_id,{field})
                VALUES (?,?,?) ON CONFLICT(user_id,task_id) DO UPDATE SET {field}=excluded.{field}''',
                (self.user_id, task_id, value))

    def reset(self, task_id: int) -> None:
        with self.store.transaction():
            self.store.connection.execute('DELETE FROM task_reminder_settings WHERE user_id=? AND task_id=?',
                                          (self.user_id, task_id))


class TaskDirectPolicy(CompanionPolicy):
    def __init__(self, preferences: Preferences, memory: FutureTaskMemory, clock) -> None:
        super().__init__(preferences, clock,
            levels={name: LevelPolicy(300, 1, 86400, no_response_seconds=300) for name in ('low', 'medium', 'high')})
        self.memory = memory

    def eligible(self, candidate: InterventionCandidate) -> bool:
        return self.memory.fresh() and candidate.dedup_key in self.memory.active_keys and super().eligible(candidate)

    def context_candidates(self, facts: list[dict]) -> list[InterventionCandidate]:
        return []

    def rank_candidates(self, candidates: list[InterventionCandidate]) -> list[InterventionCandidate]:
        return sorted(candidates, key=lambda c: (-c.priority, c.eligible_at, c.candidate_id))


def configure_task_notifications(agent) -> None:
    memory = agent.memory
    memory.settings = TaskReminderSettings(agent.store, memory.user_id)
    agent.detector = FutureTaskDetector(agent.clock)
    agent.companion = TaskDirectPolicy(Preferences(agent.store, task_identity(memory.user_id)), memory, agent.clock)


def handle_task_command(service: Any, text: str) -> bool:
    if text != '/proactive tasks' and not text.startswith('/proactive task '):
        return False
    memory = service.agent.memory
    if not isinstance(memory, FutureTaskMemory) or memory.settings is None:
        return False
    try:
        with service.dialogue_lock, service.agent._lock:
            if text == '/proactive tasks':
                service.emit(dict(type='task_reminders', fresh=memory.fresh(), tasks=[{
                    key: row.get(key) for key in ('task_id', 'title', 'due_date', 'due_time', 'scheduled_at',
                                                'remind_at', 'priority', 'status')} for row in memory.rows]))
                return True
            parts = text.split()
            task_id = int(parts[2])
            if not 0 < task_id < 2**63:
                raise ValueError('Task ID가 올바르지 않습니다.')
            if len(parts) == 4 and parts[3] == 'reset':
                memory.settings.reset(task_id)
            elif len(parts) == 5 and parts[3] in ('priority', 'remind'):
                row = next((r for r in memory.rows if r.get('task_id') == task_id), None)
                if row is None:
                    raise ValueError('/proactive tasks에서 조회된 Task ID를 사용하세요.')
                field = 'remind_at' if parts[3] == 'remind' else 'priority'
                if not FutureTaskDetector(service.clock).detect([dict(row, **{field: parts[4]})]):
                    raise ValueError('알림 시각은 시간대를 포함하고 일정일 종료 전이어야 하며, 중요도는 high/normal/low입니다.')
                memory.settings.update(task_id, field, parts[4])
            else:
                raise ValueError('/proactive task ID priority high|normal|low 또는 remind ISO시각 또는 reset')
            memory.invalidate()
            service.agent._last_refresh = None
            service.emit(dict(type='task_reminder_updated', task_id=task_id))
        wakeup = getattr(service, '_decision_wakeup', None)
        if wakeup is not None:
            wakeup.set()
    except (ValueError, IndexError) as error:
        service.emit(dict(type='task_reminder_rejected', reason=str(error)))
    return True
