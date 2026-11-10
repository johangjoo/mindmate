"""V2 Task의 시간 긴급도. 내용 중요도와 알림 가능 시각은 변경하지 않는다."""
from dataclasses import dataclass
from datetime import date, datetime, time

if __package__.startswith('mindmate.'):
    from ..proactive_v1.clock import utc
    from ..proactive_v1.memory import KST
    from ..proactive_v1.models import InterventionCandidate
    from ..proactive_v1.task_notifications import TaskDirectPolicy
else:
    from proactive_v1.clock import utc
    from proactive_v1.memory import KST
    from proactive_v1.models import InterventionCandidate
    from proactive_v1.task_notifications import TaskDirectPolicy


URGENCY_ORDER = {'overdue': 0, 'high': 1, 'normal': 2, 'low': 3, 'unknown': 4}


@dataclass(frozen=True, slots=True)
class TimeUrgency:
    level: str
    remaining_seconds: float | None
    sort_at: datetime


def calculate_time_urgency(task: dict, now: datetime) -> TimeUrgency:
    """검증된 Task의 현재 긴급도. 날짜만 있으면 남은 초를 추측하지 않는다."""
    now = utc(now)
    if task.get('timezone') != 'Asia/Seoul':
        raise ValueError('Task timezone must be Asia/Seoul')
    day = date.fromisoformat(task['due_date'])
    if task.get('time_precision') == 'date':
        level = 'normal' if day <= now.astimezone(KST).date() else 'low'
        # 정렬용 끝점일 뿐 실제 마감이나 high 승격 기준으로 사용하지 않는다.
        return TimeUrgency(level, None, utc(datetime.combine(day, time.max, KST)))
    if task.get('time_precision') not in ('hour', 'minute'):
        raise ValueError('Task time precision is unknown')
    scheduled = utc(datetime.fromisoformat(task['scheduled_at'].replace('Z', '+00:00')))
    remaining = (scheduled - now).total_seconds()
    level = ('overdue' if remaining < 0 else 'high' if remaining <= 2 * 3600
             else 'normal' if remaining <= 24 * 3600 else 'low')
    return TimeUrgency(level, remaining, scheduled)


class TimeUrgencyTaskPolicy(TaskDirectPolicy):
    """공통 전달 gate를 유지하고, V2 후보의 순서만 매번 시간으로 계산한다."""

    def rank_candidates(self, candidates: list[InterventionCandidate]) -> list[InterventionCandidate]:
        now = utc(self.clock.now())
        rows = {f'future-task:{row.get("task_id")}': row for row in self.memory.rows}

        def key(candidate: InterventionCandidate) -> tuple:
            try:
                urgency = calculate_time_urgency(rows[candidate.source_memory_id], now)
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                # 조회 실패/삭제/만료는 기존 eligible gate가 차단한다.
                urgency = TimeUrgency('unknown', None, candidate.expires_at)
            return (URGENCY_ORDER[urgency.level], urgency.sort_at,
                    candidate.eligible_at, candidate.candidate_id)

        return sorted(candidates, key=key)
