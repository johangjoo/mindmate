from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import tools  # noqa: E402


class TaskToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = patch.multiple(
            tools,
            _MEMORY_SERVER_URL="https://memory.test",
            _MEMORY_USER_ID="user",
            _MEMORY_CHARACTER_ID="study",
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()

    @staticmethod
    def _memory_result(path, params):
        if path.endswith("/future-tasks"):
            return [
                {"title": "나중 일", "due_date": None, "source_quote": "긴 원문"},
                {"title": "발표 준비", "due_date": "2026-10-29", "due_time": None},
                {"title": "발표 질의응답", "due_date": "2026-10-29", "due_time": None},
                {"title": "다음 달 일정", "due_date": "2026-11-10", "due_time": None},
            ]
        return [{
            "memory_type": "task", "selection_status": "selected",
            "event_time": "2026-10-29", "summary_for_prompt": "캡스톤 발표",
        }]

    def test_priority_mode_returns_only_nearest_dated_group(self) -> None:
        with patch.object(tools, "_memory_get", side_effect=self._memory_result):
            result = tools.list_tasks()
        self.assertEqual(result["response_mode"], "priority")
        self.assertEqual(
            [item["title"] for item in result["priority_tasks"]],
            ["발표 준비"],
        )
        self.assertEqual(result["remembered_tasks"], [])
        self.assertNotIn("future_tasks", result)
        self.assertNotIn("source_quote", str(result))

    def test_all_mode_is_available_only_when_requested(self) -> None:
        with patch.object(tools, "_memory_get", side_effect=self._memory_result):
            result = tools.list_tasks(response_mode="all")
        self.assertEqual(result["response_mode"], "all")
        self.assertEqual(result["future_task_count"], 4)
        self.assertEqual(len(result["future_tasks"]), 4)
        self.assertNotIn("source_quote", str(result))

    def test_empty_current_list_never_revives_old_dated_fact(self) -> None:
        def results(path, params):
            if path.endswith('/future-tasks'):
                return []
            return [dict(memory_type='task', selection_status='selected',
                         event_time='2026-12-02', content='취소되기 전 병원 예약'),
                    dict(memory_type='task', selection_status='candidate',
                         event_time=None, content='그래프 탐색 복습')]
        with patch.object(tools, '_memory_get', side_effect=results):
            for mode in ('priority', 'all'):
                result = tools.list_tasks(response_mode=mode)
                self.assertEqual(result['future_task_count'], 0)
                self.assertNotIn('병원 예약', str(result))
                self.assertEqual(result['general_tasks'], [{'content': '그래프 탐색 복습'}])
                self.assertIn('날짜 없는 일반', result['response_instruction'])
                self.assertEqual(result.get('remembered_tasks', result.get('tasks')), [])

    def test_date_query_uses_only_current_schedule_endpoint(self) -> None:
        with patch.object(tools, '_memory_get', return_value=[]) as get:
            result = tools.list_tasks(task_date='2026-12-02')
        get.assert_called_once_with('/users/user/future-tasks', {'limit': 100, 'task_date': '2026-12-02'})
        self.assertEqual(result['priority_tasks'], [])
        self.assertEqual(result['general_tasks'], [])

    def test_general_memory_failure_does_not_hide_valid_current_schedule(self) -> None:
        with patch.object(tools, '_memory_get', side_effect=[
                [dict(task_id=4, revision=2, title='병원', due_date='2026-12-03',
                      due_time='10:00', status='pending')], URLError('unavailable')]):
            result = tools.list_tasks()
        self.assertTrue(result['ok'])
        self.assertEqual(result['priority_tasks'][0]['task_id'], 4)
        self.assertEqual(result['priority_tasks'][0]['revision'], 2)
        self.assertFalse(result['general_tasks_available'])

    def test_current_failure_is_not_reported_as_no_schedule(self) -> None:
        with patch.object(tools, '_memory_get', side_effect=URLError('offline')):
            result = tools.list_tasks()
        self.assertFalse(result['ok'])
        self.assertNotIn('priority_tasks', result)
        with patch.object(tools, '_memory_get', return_value={'unexpected': []}):
            self.assertFalse(tools.list_tasks()['ok'])

    def test_terminal_rows_not_active_and_limit_is_disclosed(self) -> None:
        rows = [dict(title='cancelled', status='cancelled', due_date='2026-12-02'),
                dict(title='completed', status='completed', due_date='2026-12-02')]
        rows += [dict(task_id=i, title=f'일정{i}', status='pending', due_date='2026-12-03') for i in range(98)]
        with patch.object(tools, '_memory_get', side_effect=[rows, []]):
            result = tools.list_tasks(response_mode='all')
        self.assertEqual(result['future_task_count'], 98)
        self.assertTrue(result['schedule_list_may_be_truncated'])
        self.assertNotIn('cancelled', str(result['future_tasks']))
        self.assertNotIn('completed', str(result['future_tasks']))


if __name__ == "__main__":
    unittest.main()
