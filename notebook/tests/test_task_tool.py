from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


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


if __name__ == "__main__":
    unittest.main()
