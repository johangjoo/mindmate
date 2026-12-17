from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import server.main as api


def fact_row(**overrides):
    row = dict(
        memory_id=1095, external_id=None, user_id="u", content="삭제할 사실",
        summary_for_prompt="삭제할 요약", memory_type="preference", scope="shared",
        owner_character_id=None, domain_tags=["test"], importance=3, event_time=None,
        valid_until=None, validity_status="current", confidence=0.9, sensitivity="low",
        conflict_group_id=None, selection_status="selected", selection_score=0.8,
        selected_count=1, selection_miss_count=0, last_selected_at=None,
        last_reviewed_at=None, parked_reason=None, source_session_id="s",
        created_at=datetime(2026, 10, 28, tzinfo=timezone.utc),
    )
    row.update(overrides)
    return row


class FactDeleteApiTests(unittest.TestCase):
    def setUp(self):
        self.conn = Mock()

        @contextmanager
        def get_conn():
            yield self.conn

        self.patches = [
            patch.object(api, "get_conn", get_conn),
            patch.object(api, "require_user_profile"),
        ]
        for item in self.patches:
            item.start()
        api.app.dependency_overrides[api.require_api_key] = lambda: None
        self.client = TestClient(api.app)  # Do not run startup/schema writes.

    def tearDown(self):
        api.app.dependency_overrides.clear()
        for item in reversed(self.patches):
            item.stop()

    def test_requires_api_key(self):
        api.app.dependency_overrides.clear()
        response = self.client.delete("/users/u/facts/1095")
        self.assertEqual(response.status_code, 401)
        self.conn.execute.assert_not_called()

    def test_rejects_non_integer_memory_id(self):
        self.assertEqual(self.client.delete("/users/u/facts/abc").status_code, 422)
        self.conn.execute.assert_not_called()

    def test_missing_or_other_users_fact_returns_404_without_cache_rebuild(self):
        self.conn.execute.return_value.fetchone.return_value = None
        with patch.object(api, "refresh_memory_sections_after_fact_update") as refresh:
            response = self.client.delete("/users/u/facts/999")
        self.assertEqual(response.status_code, 404)
        refresh.assert_not_called()

    def test_deletes_only_this_users_fact_and_rebuilds_its_section(self):
        row = fact_row(scope="character_private", owner_character_id="study")
        self.conn.execute.return_value.fetchone.return_value = row
        with patch.object(api, "refresh_memory_sections_after_fact_update",
                          return_value=["study"]) as refresh:
            response = self.client.delete("/users/u/facts/1095")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["deleted"]["memory_id"], 1095)
        self.assertEqual(body["deleted"]["content"], "삭제할 사실")
        self.assertEqual(body["updated_memory_sections"], ["study"])

        query, params = self.conn.execute.call_args.args
        self.assertIn("DELETE FROM memory_facts", query)
        self.assertIn("user_id = %s AND memory_id = %s", query)
        self.assertEqual(params, ("u", 1095))
        refresh.assert_called_once_with(self.conn, user_id="u", results=[{"fact": row}])

    def test_section_for_deleted_legacy_private_fact_is_shared(self):
        from server.character_memory import affected_memory_sections

        sections = affected_memory_sections(
            Mock(), results=[{"fact": fact_row(scope="character_private", owner_character_id="cooking")}],
            active_character_id=None,
        )
        self.assertEqual(sections, ["shared"])
        shared = affected_memory_sections(Mock(), results=[{"fact": fact_row()}], active_character_id=None)
        self.assertEqual(shared, ["shared"])


if __name__ == "__main__":
    unittest.main()
