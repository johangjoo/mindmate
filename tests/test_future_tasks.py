from __future__ import annotations

import json
import os
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from fastapi.testclient import TestClient

from server.future_tasks import normalize_task, store_future_tasks, list_future_tasks
from server.memory import extract_session_memories
from server import main as api

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 9, 27, 3, 0, tzinfo=timezone.utc)  # noon in Seoul
QUOTE = "내일 오후 3시 30분에 발표 준비할 거야"
TURNS = [{"role": "user", "text": QUOTE}, {"role": "assistant", "text": "오후 4시에 산책해보세요"}]


def candidate(**overrides):
    return dict(title="발표 준비", due_date="2026-09-28", due_time="15:30",
                time_precision="minute", source_turn_index=0, source_quote=QUOTE) | overrides


class FutureTaskTests(unittest.TestCase):
    def test_exact_minute_and_timezone(self):
        row = normalize_task(candidate(), TURNS, now=NOW)
        self.assertEqual(row["scheduled_at"].isoformat(), "2026-09-28T15:30:00+09:00")
        self.assertFalse(row["needs_clarification"])

    def test_date_only_does_not_invent_midnight(self):
        row = normalize_task(candidate(due_time=None, time_precision="date"), TURNS, now=NOW)
        self.assertEqual(row["due_date"], date(2026, 9, 28))
        self.assertIsNone(row["scheduled_at"])
        self.assertTrue(row["needs_clarification"])

    def test_hour_and_midnight_are_preserved(self):
        for value in ("00:00", "09:00", "15:00"):
            row = normalize_task(candidate(due_time=value, time_precision="hour"), TURNS, now=NOW)
            self.assertEqual(row["due_time"].strftime("%H:%M"), value)
            self.assertIsNotNone(row["scheduled_at"])

    def test_unknown_date_is_not_stored_even_with_known_time(self):
        for changes in ({"due_date": None}, {"due_date": None, "due_time": None, "time_precision": "unspecified"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                normalize_task(candidate(**changes), TURNS, now=NOW)

    def test_no_calendar_evidence_cannot_be_replaced_by_an_invented_date(self):
        for quote in ("운동할래", "언젠가 여행하고 싶어", "오후 3시에 운동할래", "10분 뒤에 알려 줘"):
            turns = [{"role": "user", "text": quote}]
            conn = Mock()
            result = store_future_tasks(conn, "u", "s", None,
                                        [candidate(source_quote=quote)], turns, now=NOW)
            self.assertEqual(result, {"tasks": [], "skipped": 1})
            conn.execute.assert_not_called()

    def test_week_deadlines_use_original_conversation_week_and_sunday_2359(self):
        cases = [
            ("이번 주까지 제출할래", date(2026, 11, 10), date(2026, 11, 15)),
            ("다음주까지 제출할래", date(2026, 11, 10), date(2026, 11, 22)),
            ("이번 주에 준비할래", date(2026, 11, 15), date(2026, 11, 15)),
            ("다음 주까지 준비할래", date(2026, 11, 15), date(2026, 11, 22)),
            ("다음 주까지 준비할래", date(2026, 12, 31), date(2027, 1, 10)),
        ]
        for quote, origin, expected in cases:
            with self.subTest(quote=quote, origin=origin):
                task = candidate(source_quote=quote, due_date=None, due_time=None, time_precision="unspecified")
                row = normalize_task(task, [{"role": "user", "text": quote}], now=NOW, session_date=origin)
                self.assertEqual(row["due_date"], expected)
                self.assertEqual(row["due_time"].isoformat(), "23:59:00")
                self.assertEqual(row["time_precision"], "minute")
                self.assertEqual(row["scheduled_at"].isoformat(), expected.isoformat() + "T23:59:00+09:00")
                self.assertFalse(row["needs_clarification"])

    def test_week_default_corrects_llm_guess_but_keeps_explicit_day_and_time(self):
        for quote, given_date, given_time, expected_date, expected_time in [
            ("다음 주까지 제출", "2026-11-16", "00:00", date(2026, 11, 22), "23:59:00"),
            ("다음 주 화요일 오후 3시에 제출", "2026-11-17", "15:00", date(2026, 11, 17), "15:00:00"),
            ("다음 주 오후 3시까지 제출", "2026-11-16", "15:00", date(2026, 11, 22), "15:00:00"),
        ]:
            with self.subTest(quote=quote):
                row = normalize_task(candidate(source_quote=quote, due_date=given_date, due_time=given_time),
                                     [{"role": "user", "text": quote}], now=NOW, session_date=date(2026, 11, 10))
                self.assertEqual(row["due_date"], expected_date)
                self.assertEqual(row["due_time"].isoformat(), expected_time)

    def test_week_korean_clock_is_not_overwritten_by_default_deadline(self):
        for spoken, clock in [('세시', '15:00'), ('세 시', '15:00'), ('열한 시', '23:00'),
                              ('열 두 시', '12:00'), ('다섯 시 반', '17:30')]:
            quote = f'이번주 오후 {spoken}에 제출할게'
            with self.subTest(quote=quote):
                row = normalize_task(candidate(source_quote=quote, due_time=clock),
                                     [{'role':'user', 'text':quote}], now=NOW,
                                     session_date=date(2026,11,10))
                self.assertEqual(row['due_date'], date(2026,11,15))
                self.assertEqual(row['due_time'].strftime('%H:%M'), clock)
                with self.assertRaisesRegex(ValueError, 'Explicit time'):
                    normalize_task(candidate(source_quote=quote, due_time=None, time_precision='date'),
                                   [{'role':'user', 'text':quote}], now=NOW,
                                   session_date=date(2026,11,10))

    def test_old_week_deadline_is_not_shifted_to_retry_week_and_missing_origin_rejected(self):
        quote = "다음 주까지 제출할래"
        task = candidate(source_quote=quote, due_date=None, due_time=None, time_precision="unspecified")
        turns = [{"role": "user", "text": quote}]
        now = datetime(2026, 11, 10, 3, tzinfo=timezone.utc)
        for origin in (None, date(2026, 10, 20)):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                normalize_task(task, turns, now=now, session_date=origin)

    def test_week_deadline_is_rejected_at_2359_and_after(self):
        quote = "이번 주까지 제출할래"
        task = candidate(source_quote=quote, due_date=None, due_time=None, time_precision="unspecified")
        turns = [{"role": "user", "text": quote}]
        normalize_task(task, turns, session_date=date(2026, 11, 10),
                       now=datetime(2026, 11, 15, 14, 58, tzinfo=timezone.utc))
        for current in (datetime(2026, 11, 15, 14, 59, tzinfo=timezone.utc),
                        datetime(2026, 11, 15, 15, 0, tzinfo=timezone.utc)):
            with self.assertRaises(ValueError):
                normalize_task(task, turns, session_date=date(2026, 11, 10),
                               now=current)

    def test_today_future_allowed_past_rejected(self):
        normalize_task(candidate(due_date="2026-09-27", due_time="12:01"), TURNS, now=NOW)
        for changes in ({"due_date": "2026-09-26"},
                        {"due_date": "2026-09-27", "due_time": "12:00"}):
            with self.assertRaises(ValueError):
                normalize_task(candidate(**changes), TURNS, now=NOW)

    def test_timezone_date_boundary(self):
        # Still Sep 27 in UTC, already Sep 28 in Korea.
        with self.assertRaises(ValueError):
            normalize_task(candidate(due_date="2026-09-27", due_time=None, time_precision="date"),
                           TURNS, now=datetime(2026, 9, 27, 16, tzinfo=timezone.utc))

    def test_invalid_dates_times_and_precision(self):
        for changes in ({"due_date": "2026-02-30"}, {"due_time": "25:00"},
                        {"due_time": "15:30:45"}, {"due_time": "15:30+09:00"},
                        {"time_precision": "hour"}, {"due_time": None},
                        {"due_time": None, "time_precision": "unspecified"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                normalize_task(candidate(**changes), TURNS, now=NOW)

    def test_assistant_and_invented_evidence_rejected(self):
        for changes in ({"source_turn_index": 1, "source_quote": TURNS[1]["text"]},
                        {"source_turn_index": 7}, {"source_quote": "내일 수술이 있어"}):
            with self.assertRaises(ValueError):
                normalize_task(candidate(**changes), TURNS, now=NOW)

    def test_rephrased_title_has_same_source_identity(self):
        a = normalize_task(candidate(), TURNS, now=NOW)
        b = normalize_task(candidate(title="발표 준비하기"), TURNS, now=NOW)
        self.assertEqual(a["source_key"], b["source_key"])

    def test_extraction_uses_one_call_and_original_session_date(self):
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps({"facts": [], "future_tasks": [candidate()]})))])
        with patch("server.memory.MODEL_EXTRACTION", "gpt-5.5"), patch("server.memory.get_client", return_value=client):
            facts, tasks = extract_session_memories(TURNS, date(2026, 9, 27), "study")
        self.assertEqual(facts, [])
        self.assertEqual(tasks[0]["due_time"], "15:30")
        client.chat.completions.create.assert_called_once()
        prompt = client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
        self.assertIn("2026-09-27", prompt)
        self.assertIn('"index": 0', prompt)
        self.assertIn("오전/오후가 불명확", prompt)

    def test_malformed_extraction_is_not_silent_success(self):
        for content in ("not json", '{"facts": []}', '{"facts": {}, "future_tasks": []}'):
            client = Mock()
            client.chat.completions.create.return_value = SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content=content))])
            with patch("server.memory.MODEL_EXTRACTION", "gpt-5.5"), patch("server.memory.get_client", return_value=client), self.assertRaises(ValueError):
                extract_session_memories(TURNS, date(2026, 9, 27))

    def test_new_read_api_requires_auth_and_valid_date(self):
        client = TestClient(api.app)  # Do not run startup/schema writes.
        response = client.get("/users/example/future-tasks")
        self.assertEqual(response.status_code, 401)
        api.app.dependency_overrides[api.require_api_key] = lambda: None
        try:
            self.assertEqual(client.get("/users/example/future-tasks?task_date=bad").status_code, 422)
        finally:
            api.app.dependency_overrides.clear()

    def test_session_pipeline_stores_tasks_even_without_facts(self):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = dict(
            session_id="s", character_id="study", session_date=date(2026, 9, 27),
            transcript=TURNS, raw_text=QUOTE)

        @contextmanager
        def get_conn():
            yield conn

        with patch.object(api, "get_conn", get_conn), \
             patch.object(api.memory_pending, "lock_user", return_value=True), \
             patch.object(api.task_processing, "managed_sessions", return_value=set()), \
             patch.object(api.task_processing, "assert_sessions_ready", return_value=set()), \
             patch.object(api, "require_user_profile"), \
             patch.object(api, "extract_session_memories", return_value=([], [candidate()])), \
             patch.object(api, "store_facts", return_value=[]), \
             patch.object(api, "store_future_tasks", return_value={"tasks": [], "skipped": 0}) as store, \
             patch.object(api, "refresh_memory_sections_after_fact_update", return_value=[]):
            result = api.extract_session("u", "s")
        store.assert_called_once_with(conn, "u", "s", "study", [candidate()], TURNS, session_date=date(2026, 9, 27))
        self.assertEqual(result["future_tasks_skipped"], 0)


@unittest.skipUnless(os.getenv("FUTURE_TASK_TEST_DATABASE_URL"), "requires explicit isolated PostgreSQL test URL")
class FutureTaskDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ["FUTURE_TASK_TEST_DATABASE_URL"], row_factory=dict_row)
        # All DDL and synthetic rows are rolled back, including this isolated schema.
        schema = "future_test_" + uuid4().hex
        self.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        self.conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        self.conn.execute("CREATE TABLE users(user_id TEXT PRIMARY KEY)")
        self.conn.execute("INSERT INTO users VALUES('u'),('other')")
        self.conn.execute("CREATE TABLE raw_sessions (session_id TEXT PRIMARY KEY,user_id TEXT,session_date DATE,character_id TEXT)")
        self.conn.execute("INSERT INTO raw_sessions VALUES ('s','u','2026-09-27',NULL), ('other','other','2026-09-27',NULL)")
        self.conn.execute('''CREATE TABLE memory_pending_sessions(session_id TEXT,user_id TEXT,session_date DATE,
            character_id TEXT,enqueue_id BIGINT,enqueued_at TIMESTAMPTZ,completed_at TIMESTAMPTZ)''')
        migration = (ROOT / "server/migrations/001_future_tasks.sql").read_text(encoding="utf-8")
        self.conn.execute(migration)
        self.conn.execute(migration)  # Idempotent migration.
        self.conn.execute('ALTER TABLE future_tasks ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        self.conn.execute((ROOT / 'server/migrations/009_immediate_tasks.sql').read_text(encoding='utf-8'))

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def save(self, **changes):
        return store_future_tasks(self.conn, "u", "s", "study", [candidate(**changes)], TURNS, now=NOW)

    def test_persist_retry_query_and_tenant_isolation(self):
        row = self.save()["tasks"][0]
        retry = self.save(title="발표 준비하기")["tasks"][0]
        self.assertEqual(row["task_id"], retry["task_id"])
        self.assertEqual(row["scheduled_at"].astimezone(timezone.utc).hour, 6)
        self.assertEqual(len(list_future_tasks(self.conn, "u", ready_only=True)), 1)
        self.assertEqual(list_future_tasks(self.conn, "other"), [])
        self.assertEqual(len(list_future_tasks(self.conn, "u", character_id="cooking")), 1)
        self.assertEqual(list_future_tasks(self.conn, "u", task_date=date(2026, 9, 29)), [])

    def test_date_only_not_ready_and_invalid_not_stored(self):
        self.save(due_time=None, time_precision="date")
        self.assertEqual(len(list_future_tasks(self.conn, "u")), 1)
        self.assertEqual(list_future_tasks(self.conn, "u", ready_only=True), [])
        result = self.save(due_date="2026-09-26")
        self.assertEqual(result["skipped"], 1)

    def test_reextract_does_not_reactivate_completed_task(self):
        self.save()
        self.conn.execute("UPDATE future_tasks SET status='completed'")
        self.save()
        self.assertEqual(list_future_tasks(self.conn, "u"), [])

    def test_reextract_preserves_manual_postponement(self):
        self.save()
        self.conn.execute("UPDATE future_tasks SET revision=1,title='manual',due_date='2026-10-01'")
        result = self.save(title='extracted again')
        self.assertEqual(result['skipped'],1)
        row = list_future_tasks(self.conn,'u')[0]
        self.assertEqual(row['title'],'manual')
        self.assertEqual(row['due_date'],date(2026,10,1))

    def delete_task(self, task_id, user='u'):
        from server.task_processing import record_task_deleted
        self.conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE', (user,))
        row = self.conn.execute('SELECT * FROM future_tasks WHERE task_id=%s AND user_id=%s FOR UPDATE',
                                (task_id,user)).fetchone()
        record_task_deleted(self.conn, user, row)
        self.conn.execute('DELETE FROM future_tasks WHERE task_id=%s AND user_id=%s', (task_id,user))

    def test_deleted_legacy_schedule_not_recreated_from_same_source(self):
        row = self.save()['tasks'][0]
        self.delete_task(row['task_id'])
        self.assertEqual(self.save(title='발표 자료 준비'), {'tasks':[], 'skipped':1})
        self.assertEqual(list_future_tasks(self.conn,'u'), [])

    def test_deleted_manually_edited_schedule_keeps_original_source_identity(self):
        row = self.save()['tasks'][0]
        self.conn.execute("UPDATE future_tasks SET revision=1,title='수정한 제목',due_date='2026-10-01' WHERE task_id=%s",
                          (row['task_id'],))
        self.delete_task(row['task_id'])
        self.assertEqual(self.save(), {'tasks':[], 'skipped':1})

    def test_deleted_occurrence_suppressed_cross_session_not_cross_user_or_new_day(self):
        row = self.save()['tasks'][0]
        self.delete_task(row['task_id'])
        self.conn.execute("INSERT INTO raw_sessions VALUES('s2','u','2026-09-27',NULL)")
        same = store_future_tasks(self.conn,'u','s2',None,[candidate(title='발표  준비')],TURNS,now=NOW)
        self.assertEqual(same, {'tasks':[], 'skipped':1})
        another_user = store_future_tasks(self.conn,'other','other',None,[candidate()],TURNS,now=NOW)
        self.assertEqual(len(another_user['tasks']), 1)
        another_day = self.save(due_date='2026-09-29')
        self.assertEqual(len(another_day['tasks']), 1)
        another_time = self.save(due_time='16:30')
        self.assertEqual(len(another_time['tasks']), 1)

    def test_legacy_writer_works_before_task_history_migration(self):
        self.conn.execute('DROP TABLE task_processing_events')
        self.assertEqual(len(self.save()['tasks']),1)

    def test_one_utterance_can_have_two_occurrences(self):
        turns = [{"role": "user", "text": "내일과 모레 오후 3시 30분에 운동할 거야"}]
        tasks = [candidate(source_quote=turns[0]["text"], due_date=day)
                 for day in ("2026-09-28", "2026-09-29")]
        store_future_tasks(self.conn, "u", "s", "study", tasks, turns, now=NOW)
        self.assertEqual(len(list_future_tasks(self.conn, "u")), 2)

    def test_read_api_serializes_real_database_rows(self):
        self.save()

        @contextmanager
        def get_conn():
            yield self.conn

        api.app.dependency_overrides[api.require_api_key] = lambda: None
        try:
            with patch.object(api, "get_conn", get_conn):
                response = TestClient(api.app).get("/users/u/future-tasks?ready_only=true")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()[0]["due_time"], "15:30:00")
            self.assertNotIn("source_key", response.json()[0])
        finally:
            api.app.dependency_overrides.clear()


if __name__ == "__main__":
    unittest.main()
