from __future__ import annotations

import asyncio
import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock, patch

from server import memory, memory_writer as writer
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
    def test_mini_extract_maps_real_sources_and_preserves_private_scope(self):
        task = dict(title="발표", due_date="2026-11-05", due_time=None, time_precision="date",
                    source_turn_index=0, source_quote=TURNS[2]["text"], source_turn_ids=["t2"])
        client = client_response(dict(facts=[fact()], future_tasks=[task]))
        with patch.object(memory, "MODEL_EXTRACTION", "gpt-5.4-mini-2026-03-17"), \
             patch.object(memory, "get_client", return_value=client):
            facts, tasks = memory.extract_session_memories(TURNS, date(2026, 10, 28), "study")
        self.assertEqual(facts[0]["scope"], "character_private")
        self.assertEqual(facts[0]["event_time"], "2026-11-05")
        self.assertEqual(tasks[0]["source_turn_index"], 2)
        args = client.with_options.return_value.chat.completions.create.call_args.kwargs
        self.assertEqual(args["reasoning_effort"], "medium")
        self.assertEqual(args["max_completion_tokens"], 100000)
        self.assertEqual(args["messages"][0]["role"], "system")
        data = json.loads(args["messages"][1]["content"])
        self.assertEqual(data["active_character"], "study")
        self.assertEqual(data["as_of_date"], "2026-10-28")
        client.with_options.assert_called_once_with(timeout=180.0, max_retries=0)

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
        with patch.object(MemoryServerClient,"_post_json",side_effect=[dict(session_id="s"),{}]) as post:
            asyncio.run(client.save_session([TURNS[0]],extract=True))
        self.assertEqual(post.call_args_list[0].kwargs,{})
        self.assertEqual(post.call_args_list[1].kwargs,{"timeout_seconds":900})

    def test_failed_extract_leaves_raw_session_without_automatic_retry(self):
        client=MemoryServerClient("http://localhost", "test", "key")
        with patch.object(MemoryServerClient,"_post_json",side_effect=[dict(session_id="s"),RuntimeError("failed")]) as post:
            with self.assertRaises(RuntimeError):
                asyncio.run(client.save_session([TURNS[0]],extract=True))
            self.assertEqual(post.call_count,2)


if __name__ == "__main__":
    unittest.main()
