"""실제 V2 정책과 큐로 시간에 따른 선택 순서를 확인한다. 외부 장치는 Mock이다."""
from datetime import timedelta

import pytest

from proactive_v1.tests.test_rule_v1 import NOW, task
from proactive_v1.tests.test_task_reminders import task_v2, tmp_path
from proactive_v2.task_urgency import calculate_time_urgency


def timed(task_id, hour, *, day='2026-10-28', priority='normal', remind='2026-10-28T12:00:00+09:00'):
    return task(task_id=task_id, due_date=day, due_time=f'{hour:02}:00:00',
                scheduled_at=f'{day}T{hour:02}:00:00+09:00', priority=priority, remind_at=remind)


def date_only(task_id, day='2026-10-28'):
    return task(task_id=task_id, due_date=day, due_time=None, scheduled_at=None,
                time_precision='date', needs_clarification=True,
                remind_at='2026-10-28T12:00:00+09:00')


def ranked_sources(item):
    item.agent.refresh_candidates(force=True)
    ready = item.agent.queue.ready(item.clock.now())
    return [c.source_memory_id for c in item.agent.companion.rank_candidates(ready)]


def test_v2_selects_nearest_time_even_when_db_priority_and_reminder_time_disagree(tmp_path):
    item, _ = task_v2(tmp_path, rows=[
        timed(1, 18, priority='high', remind='2026-10-28T10:00:00+09:00'),
        timed(2, 16, priority='low', remind='2026-10-28T14:00:00+09:00'),
    ])
    try:
        output = item.agent.tick()
        assert output.action.value == 'INTERVENE'
        assert item.agent.queue.get(output.candidate_id).source_memory_id == 'future-task:2'
        assert item.agent.queue.get(output.candidate_id).priority == 1  # DB 값은 보존한다.
    finally:
        item.close()


def test_v2_orders_overdue_near_today_date_only_and_later_tasks(tmp_path):
    item, _ = task_v2(tmp_path, rows=[
        timed(1, 16, day='2026-10-29'), date_only(2), timed(3, 18),
        timed(4, 16), timed(5, 14),
    ])
    try:
        assert ranked_sources(item) == [f'future-task:{i}' for i in (5, 4, 3, 2, 1)]
    finally:
        item.close()


def test_v2_date_only_does_not_become_two_hour_deadline_at_night(tmp_path):
    item, _ = task_v2(tmp_path, rows=[date_only(1), timed(2, 0, day='2026-10-29')])
    try:
        assert ranked_sources(item) == ['future-task:1', 'future-task:2']
        item.clock.advance(8 * 3600)  # 23:00 KST: 내일 00:00 일정은 한 시간 남았다.
        assert ranked_sources(item) == ['future-task:2', 'future-task:1']
    finally:
        item.close()


def test_v2_urgency_does_not_make_future_reminder_eligible(tmp_path):
    item, _ = task_v2(tmp_path, rows=[
        timed(1, 16, remind='2026-10-28T15:30:00+09:00'), timed(2, 18),
    ])
    try:
        output = item.agent.tick()
        assert item.agent.queue.get(output.candidate_id).source_memory_id == 'future-task:2'
    finally:
        item.close()


@pytest.mark.parametrize('seconds,level', [
    (-1, 'overdue'), (0, 'high'), (1, 'high'), (7200, 'high'),
    (7201, 'normal'), (86400, 'normal'), (86401, 'low'),
])
def test_time_urgency_boundaries_use_actual_schedule_not_day_end(seconds, level):
    row = timed(1, 17)
    # 17:00 KST는 08:00 UTC. 다른 UTC offset 표현도 같은 시각이다.
    row['scheduled_at'] = '2026-10-28T08:00:00Z'
    urgency = calculate_time_urgency(row, NOW + timedelta(seconds=7200 - seconds))
    assert urgency.level == level
    assert urgency.remaining_seconds == seconds


def test_date_only_uses_korean_calendar_day_without_fabricating_remaining_seconds():
    row = date_only(1, '2026-10-29')
    before = calculate_time_urgency(row, NOW + timedelta(hours=8, minutes=59))
    after = calculate_time_urgency(row, NOW + timedelta(hours=9))
    assert before.level == 'low'
    assert after.level == 'normal'
    assert before.remaining_seconds is after.remaining_seconds is None


def test_v2_keeps_global_five_minute_interval_and_does_not_repeat_delivered_task(tmp_path):
    item, _ = task_v2(tmp_path, rows=[timed(1, 16), timed(2, 17)])
    try:
        output = item.agent.tick()
        assert item.agent.queue.get(output.candidate_id).source_memory_id == 'future-task:1'
        assert item.agent.prepare_playback(output.output_id)
        item.agent.confirm_delivery(output.output_id, delivered=True)
        assert ranked_sources(item) == ['future-task:2']
        item.clock.advance(299)
        assert item.agent.companion.hold_reason(item.agent) == 'direct_cooldown_or_no_response'
        item.clock.advance(1)
        assert item.agent.companion.hold_reason(item.agent) is None
        assert ranked_sources(item) == ['future-task:2']
    finally:
        item.close()


def test_v2_urgency_does_not_resurrect_previous_days_tasks(tmp_path):
    item, _ = task_v2(tmp_path, rows=[timed(1, 14), timed(2, 16, day='2026-10-29')])
    try:
        assert ranked_sources(item) == ['future-task:1', 'future-task:2']
        item.clock.advance(9 * 3600)  # KST 자정: 전날 일정은 기존 정책대로 만료한다.
        assert ranked_sources(item) == ['future-task:2']
    finally:
        item.close()


def test_v2_reorders_after_server_changes_scheduled_time(tmp_path):
    item, helper = task_v2(tmp_path, rows=[timed(1, 16), timed(2, 17)])
    try:
        assert ranked_sources(item) == ['future-task:1', 'future-task:2']
        helper.list_future_tasks.return_value = [timed(1, 18), timed(2, 17)]
        assert ranked_sources(item) == ['future-task:2', 'future-task:1']
    finally:
        item.close()


def test_v2_missing_snapshot_cannot_bypass_task_gate(tmp_path):
    item, helper = task_v2(tmp_path, rows=[timed(1, 16)])
    try:
        item.agent.refresh_candidates(force=True)
        ready = item.agent.queue.ready(NOW)
        helper.list_future_tasks.side_effect = TimeoutError()
        item.agent.refresh_candidates(force=True)
        assert item.agent.companion.rank_candidates(ready) == ready
        assert not item.agent.companion.eligible(ready[0])
        assert item.agent.tick().action.value == 'WAIT'
    finally:
        item.close()
