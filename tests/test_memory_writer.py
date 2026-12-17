from __future__ import annotations

import asyncio
import json
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from server import memory, memory_writer as writer
from server.memory_lifecycle import derive_valid_until
from server.future_tasks import store_future_tasks
from src.memory_server_client import MemoryServerClient


def fact(**changes):
    return dict(content="발표일은 11월 5일이다.", summary_for_prompt="발표 11월 5일",
        memory_type="task", scope="character_private", owner_character_id="study",
        domain_tags=["발표"], importance=4, event_time="2026-11-05", valid_until=None,
        confidence=1.0, sensitivity="normal", conflict_group_id="발표_날짜",
        validity_status="current", source_turn_ids=["t2"]) | changes


TURNS = [dict(role="user", text="발표 준비 중이야"),
         dict(role="assistant", text="11월 3일에 연습해보세요"),
         dict(role="user", text="발표가 11월 5일로 변경됐어")]


def client_response(data, finish="stop"):
    client = Mock()
    response = SimpleNamespace(usage=None, model="gpt-5.4-mini-2026-03-17", choices=[
        SimpleNamespace(finish_reason=finish, message=SimpleNamespace(
            content=json.dumps(data, ensure_ascii=False), refusal=None))])
    client.with_options.return_value.chat.completions.create.return_value = response
    return client


class MiniWriterTests(unittest.TestCase):
    def test_mini_output_skips_undated_task_but_keeps_fact_and_resolves_week_at_storage(self):
        turns = [dict(role="user", text="운동을 다시 하고 싶어"),
                 dict(role="user", text="다음 주까지 발표 자료를 제출할래")]
        tasks = [dict(title="운동", due_date=None, due_time=None, time_precision="unspecified",
                      source_quote=turns[0]["text"], source_turn_ids=["t0"]),
                 dict(title="발표 자료 제출", due_date=None, due_time=None, time_precision="unspecified",
                      source_quote=turns[1]["text"], source_turn_ids=["t1"])]
        ordinary = fact(content="사용자는 운동을 다시 하고 싶다고 말했다.", summary_for_prompt="운동 재개 희망",
                        memory_type="current_state", event_time=None, source_turn_ids=["t0"])
        client = client_response(dict(facts=[ordinary], future_tasks=tasks))
        facts, parsed = writer.extract(client, "gpt-5.4-mini", turns, date(2026, 11, 10), "study")
        conn = Mock()
        # Simulate a pre-009 legacy DB: history lookup, then the valid task insert.
        conn.execute.side_effect = [Mock(fetchone=Mock(return_value={"present": False})),
                                    Mock(fetchone=Mock(return_value={"task_id": 1}))]
        result = store_future_tasks(conn, "u", "s", "study", parsed, turns,
                                    session_date=date(2026, 11, 10),
                                    now=datetime(2026, 11, 10, 3, tzinfo=timezone.utc))
        self.assertEqual(facts, [ordinary | {"scope": "shared", "owner_character_id": None}])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(conn.execute.call_count, 2)
        self.assertIn("INSERT INTO future_tasks", conn.execute.call_args.args[0])
        args = conn.execute.call_args.args[1]
        self.assertEqual(args[4], date(2026, 11, 22))
        self.assertEqual(args[5].isoformat(), "23:59:00")
        self.assertEqual(args[8].isoformat(), "2026-11-22T23:59:00+09:00")
        prompt = client.with_options.return_value.chat.completions.create.call_args.kwargs["messages"][0]["content"]
        self.assertIn("날짜 또는 달력상의 기간 단서가 없는 계획은 future_tasks에 넣지 않는다", prompt)
        self.assertIn("일요일 23:59", prompt)

    def test_mini_extract_maps_real_sources_and_normalizes_legacy_private_scope(self):
        task = dict(title="발표", due_date="2026-11-05", due_time=None, time_precision="date",
                    source_turn_index=0, source_quote=TURNS[2]["text"], source_turn_ids=["t2"])
        client = client_response(dict(facts=[fact()], future_tasks=[task]))
        with patch.object(memory, "MODEL_EXTRACTION", "gpt-5.4-mini-2026-03-17"), \
             patch.object(memory, "get_client", return_value=client):
            facts, tasks = memory.extract_session_memories(TURNS, date(2026, 10, 28), "study")
        self.assertEqual(facts[0]["scope"], "shared")
        self.assertIsNone(facts[0]["owner_character_id"])
        self.assertEqual(facts[0]["event_time"], "2026-11-05")
        self.assertEqual(tasks[0]["source_turn_index"], 2)
        args = client.with_options.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(args["reasoning_effort"], "medium")
        self.assertEqual(args["max_completion_tokens"], 100000)
        self.assertEqual(args["messages"][0]["role"], "system")
        data = json.loads(args["messages"][1]["content"])
        self.assertEqual(data["memory_scope"], "user_shared")
        self.assertEqual(data["source_character"], "study")
        self.assertNotIn("active_character", data)
        self.assertEqual(data["as_of_date"], "2026-10-28")
        client.with_options.assert_called_once_with(timeout=180.0, max_retries=0)

    def test_common_scope_preserves_topics_sources_and_restricted_facts(self):
        sources = {"t2": dict(index=2, text=TURNS[2]["text"])}
        items = [fact(owner_character_id="cooking", domain_tags=["요리", "학습"]),
                 fact(scope="blocked", sensitivity="sensitive"),
                 fact(scope="shared", owner_character_id=None, sensitivity="sensitive")]
        facts, _ = writer.validate_extraction(dict(facts=items, future_tasks=[]), sources)
        self.assertEqual([f["scope"] for f in facts], ["shared", "blocked", "shared"])
        self.assertTrue(all(f["owner_character_id"] is None for f in facts))
        self.assertEqual(facts[0]["domain_tags"], ["요리", "학습"])
        self.assertEqual(facts[0]["source_turn_ids"], ["t2"])
        self.assertEqual(facts[1]["sensitivity"], "sensitive")
        self.assertEqual(facts[2]["sensitivity"], "sensitive")

    def test_direct_store_uses_same_user_common_candidates_and_keeps_blocked(self):
        for item, expected_scope in [(fact(), "shared"),
                                      (fact(scope="blocked", sensitivity="sensitive"), "blocked")]:
            with self.subTest(scope=expected_scope):
                conn = Mock()
                conn.execute.return_value.fetchall.return_value = []
                conn.execute.return_value.fetchone.return_value = {"memory_id": 9}
                with patch.object(memory, "embed", return_value=[0.0] * 1536):
                    memory.store_facts(conn, "user-a", "source-1", date(2026, 10, 28),
                                       [item], active_character_id="cooking")
                candidate_args = conn.execute.call_args_list[0].args[1]
                self.assertEqual(candidate_args[1:4], ("user-a", expected_scope, None))
                inserted = conn.execute.call_args_list[1].args[1]
                self.assertEqual(inserted[0], "user-a")
                self.assertEqual(inserted[5:8], (expected_scope, None, item["domain_tags"]))
                self.assertEqual(inserted[13], item["sensitivity"])
                self.assertEqual(inserted[17], "source-1")

    def test_common_recent_meals_keep_expiry_independent_of_source_mode(self):
        for memory_type in ["recent_meal", "recent_cooking_event"]:
            for owner in [None, "study", "cooking"]:
                with self.subTest(memory_type=memory_type, owner=owner):
                    self.assertEqual(derive_valid_until(memory_type=memory_type,
                        owner_character_id=owner, event_time=date(2026, 12, 1),
                        explicit_valid_until=None), date(2026, 12, 8))
        self.assertIsNone(derive_valid_until(memory_type="preference",
            owner_character_id=None, event_time=date(2026, 12, 1), explicit_valid_until=None))
        self.assertEqual(derive_valid_until(memory_type="recent_meal", owner_character_id=None,
            event_time=date(2026, 12, 1), explicit_valid_until=date(2026, 12, 3)), date(2026, 12, 3))

    def test_invalid_fact_or_source_rejects_entire_response(self):
        sources = {"t2": dict(index=2, text=TURNS[2]["text"])}
        for change in [dict(source_turn_ids=["t1"]), dict(source_turn_ids=[]),
                       dict(source_turn_ids=[{}]), dict(importance=7),
                       dict(event_time="2026-02-30"), dict(owner_character_id=None),
                       dict(scope="shared", owner_character_id="study"),
                       dict(summary_for_prompt=""), dict(sensitivity="public")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                writer.validate_extraction(dict(facts=[fact(), fact(**change)], future_tasks=[]), sources)

    def test_invented_task_quote_rejected(self):
        with self.assertRaises(ValueError):
            writer.validate_extraction(dict(facts=[], future_tasks=[dict(source_turn_ids=["t2"],
                source_quote="없는 약속")]), {"t2":dict(index=2, text=TURNS[2]["text"])})

    def test_truncated_output_not_treated_as_empty_success(self):
        client = client_response(dict(facts=[], future_tasks=[]), finish="length")
        with self.assertRaises(ValueError):
            writer.extract(client, "gpt-5.4-mini", TURNS, date(2026, 10, 28), "study")

    def test_assistant_only_never_calls_api(self):
        client=Mock()
        self.assertEqual(writer.extract(client, "gpt-5.4-mini", [TURNS[1]], None, None), ([], []))
        client.with_options.assert_not_called()

    def test_update_requires_candidate_id_and_errors_never_become_add(self):
        candidates=[dict(memory_id=7, content="발표일은 10월 29일이다.")]
        for decision in [dict(action="UPDATE",target_id=999), dict(action="DELETE"),
                         dict(action="NOOP", target_id="7"), dict(action="UPDATE", target_id=True)]:
            with self.subTest(decision=decision), patch.object(memory,"MODEL_EXTRACTION","gpt-5.4-mini"), \
                 patch.object(memory,"get_client",return_value=client_response(decision)), self.assertRaises(ValueError):
                memory.decide_update(fact(), candidates)
        client=Mock();client.with_options.side_effect=RuntimeError("offline")
        with patch.object(memory,"MODEL_EXTRACTION","gpt-5.4-mini"), \
             patch.object(memory,"get_client",return_value=client), self.assertRaises(RuntimeError):
            memory.decide_update(fact(),candidates)

    def test_valid_update_and_no_candidates(self):
        result=writer.decide(client_response(dict(action="UPDATE",target_id=7)),"gpt-5.4-mini",
                             fact(),[dict(memory_id=7,content="발表日")])
        self.assertEqual(result["target_id"],7)
        with patch.object(memory,"get_client") as client:
            self.assertEqual(memory.decide_update(fact(),[])["action"],"ADD")
            client.assert_not_called()

    def test_extraction_timeout_is_separate_from_raw_save(self):
        client=MemoryServerClient("http://localhost", "test", "key")
        def reply(url, payload, **kwargs):
            return (dict(session_id=payload["client_session_id"], memory_queue={"enqueued": payload["enqueue_memory"]})
                    if url.endswith('/sessions') else {})
        with patch.object(MemoryServerClient,"_post_json",side_effect=reply) as post:
            asyncio.run(client.save_session([TURNS[0]],extract=True))
        self.assertEqual(post.call_args_list[0].kwargs,{})
        self.assertEqual(post.call_args_list[1].kwargs,{"timeout_seconds":900})

    def test_failed_extract_leaves_raw_session_without_automatic_retry(self):
        client=MemoryServerClient("http://localhost", "test", "key")
        def reply(url, payload, **kwargs):
            if url.endswith('/sessions'):
                return dict(session_id=payload["client_session_id"], memory_queue={"enqueued": payload["enqueue_memory"]})
            raise RuntimeError("failed")
        with patch.object(MemoryServerClient,"_post_json",side_effect=reply) as post:
            with self.assertRaises(RuntimeError):
                asyncio.run(client.save_session([TURNS[0]],extract=True))
            self.assertEqual(post.call_count,2)


if __name__ == "__main__":
    unittest.main()
