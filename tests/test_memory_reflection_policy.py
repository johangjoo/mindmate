"""Optional TEMP PostgreSQL checks: summaries must not bypass fact restrictions."""
from __future__ import annotations

import json
import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from server import memory


@unittest.skipUnless(os.getenv("MINDMATE_TEST_DATABASE_URL"), "requires TEMP PostgreSQL test URL")
class ReflectionPolicyDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ["MINDMATE_TEST_DATABASE_URL"],
                                   row_factory=dict_row, connect_timeout=6)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        register_vector(self.conn)
        self.conn.execute("""CREATE TEMP TABLE users (
            user_id text PRIMARY KEY, user_name text, age integer, job text,
            location text, habit text, persona text)""")
        self.conn.execute("""CREATE TEMP TABLE memory_facts (
            memory_id bigint PRIMARY KEY, user_id text NOT NULL, content text,
            memory_type text, importance integer, event_time date,
            created_at timestamptz DEFAULT now(), scope text NOT NULL,
            sensitivity text NOT NULL, validity_status text NOT NULL,
            selection_status text NOT NULL DEFAULT 'candidate',
            valid_until date)""")
        self.conn.execute("""CREATE TEMP TABLE reflections (
            reflection_id bigserial PRIMARY KEY, user_id text NOT NULL,
            summary text, source_memory_ids bigint[], embedding vector(3),
            created_at timestamptz DEFAULT now())""")
        for table in ("users", "memory_facts", "reflections"):
            self.assertEqual(self.conn.execute(
                "SELECT relpersistence FROM pg_class WHERE oid=%s::regclass",
                (table,)).fetchone()["relpersistence"], "t")
        self.conn.execute("INSERT INTO users(user_id,user_name) VALUES ('u','fixture')")
        self.vector = np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
        self.clock = patch.object(memory, "server_today", return_value=date(2026, 12, 1))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        fixtures = [
            (1, "u", "allowed-a", "shared", "normal", "current", None),
            (2, "u", "allowed-b", "character_private", "normal", "current", None),
            (3, "u", "forbidden-blocked", "blocked", "normal", "current", None),
            (4, "u", "forbidden-sensitive", "shared", "sensitive", "current", None),
            (5, "u", "forbidden-outdated", "shared", "normal", "outdated", None),
            (6, "u", "forbidden-expired", "shared", "normal", "current", date(2026, 12, 1)),
            (7, "other", "forbidden-other", "shared", "normal", "current", None),
            (8, "u", "forbidden-selection-blocked", "shared", "normal", "current", None),
        ]
        for values in fixtures:
            self.conn.execute("""INSERT INTO memory_facts
                (memory_id,user_id,content,scope,sensitivity,validity_status,valid_until,
                 memory_type,importance,event_time)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'preference',4,'2026-12-01')""", values)
        self.conn.execute("UPDATE memory_facts SET selection_status='blocked' WHERE memory_id=8")

    def add_reflection(self, summary, ids, *, user="u"):
        return self.conn.execute("""INSERT INTO reflections
            (user_id,summary,source_memory_ids,embedding) VALUES (%s,%s,%s,%s)
            RETURNING reflection_id""", (user, summary, ids, self.vector)).fetchone()["reflection_id"]

    def test_retrieval_and_legacy_block_exclude_restricted_or_missing_sources(self):
        good = self.add_reflection("allowed-insight", [1, 2])
        for ids in ([1, 3], [4], [5], [6], [7], [8], [999], [None], [], None):
            self.add_reflection("forbidden-insight", ids)
        self.add_reflection("forbidden-other-insight", [7], user="other")
        with patch.object(memory, "embed", return_value=self.vector):
            rows = memory.retrieve_reflections(self.conn, "u", "fixture", k=50)
        self.assertEqual([r["reflection_id"] for r in rows], [good])
        block = memory.build_memory_block(self.conn, "u", k_reflections=50)
        self.assertIn("allowed-a", block["text"])
        self.assertIn("allowed-b", block["text"])
        self.assertIn("allowed-insight", block["text"])
        self.assertNotIn("forbidden", block["text"])

    def test_changed_or_deleted_source_removes_existing_summary(self):
        self.add_reflection("allowed-insight", [1, 2])
        with patch.object(memory, "embed", return_value=self.vector):
            self.assertEqual(len(memory.retrieve_reflections(self.conn, "u", "fixture")), 1)
            self.conn.execute("UPDATE memory_facts SET sensitivity='sensitive' WHERE memory_id=1")
            self.assertEqual(memory.retrieve_reflections(self.conn, "u", "fixture"), [])
            self.conn.execute("UPDATE memory_facts SET sensitivity='normal' WHERE memory_id=1")
            self.conn.execute("DELETE FROM memory_facts WHERE memory_id=2")
            self.assertEqual(memory.retrieve_reflections(self.conn, "u", "fixture"), [])

    def test_generation_and_consolidation_receive_only_eligible_same_user_facts(self):
        client = Mock()
        def answer(**kwargs):
            prompt = kwargs["messages"][0]["content"]
            self.assertIn("allowed-a", prompt)
            self.assertIn("allowed-b", prompt)
            self.assertNotIn("forbidden", prompt)
            data = {"reflections": [{"summary": "allowed-insight", "source_ids": [1, 2]}],
                    "facts": [{"content": "allowed-consolidated", "memory_type": "preference",
                               "importance": 4, "event_time": "2026-12-01"}]}
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content=json.dumps(data)))])
        client.chat.completions.create.side_effect = answer
        with patch.object(memory, "get_client", return_value=client), \
             patch.object(memory, "embed", return_value=self.vector):
            written = memory.reflect(self.conn, "u")
            combined = memory.consolidate_facts(self.conn, "u")
        self.assertEqual(written[0]["source_memory_ids"], [1, 2])
        self.assertEqual(combined[0]["content"], "allowed-consolidated")
        self.assertEqual(client.chat.completions.create.call_count, 2)


if __name__ == "__main__":
    unittest.main()
