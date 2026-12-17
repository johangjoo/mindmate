from __future__ import annotations

import copy
import json
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from server import memory, memory_batch as batch, memory_writer
from server.future_tasks import normalize_task


def session(session_id="first", day="2026-11-02", text="다음 주까지 발표 자료를 제출할래", **changes):
    return dict(session_id=session_id, user_id="batch-test", session_date=day,
                character_id="study", transcript=[dict(role="user", text=text)]) | changes


def fact(**changes):
    return dict(content="발표는 11월 20일이다.", summary_for_prompt="발표 11월 20일",
                memory_type="task", scope="character_private", owner_character_id="study",
                domain_tags=["발표"], importance=4, event_time="2026-11-20", valid_until=None,
                confidence=1.0, sensitivity="normal", conflict_group_id="발표_날짜",
                validity_status="current", source_turn_ids=["s0:t0"]) | changes


def task(**changes):
    return dict(title="발표 자료 제출", due_date=None, due_time=None,
                time_precision="unspecified", source_turn_index=999,
                source_quote="다음 주까지 발표 자료를 제출할래",
                source_turn_ids=["s0:t0"]) | changes


class BatchExtractionTests(unittest.TestCase):
    def test_foreign_original_turns_and_korean_search_fields_are_independent(self):
        quote = '明日午後３時半に佐藤さんと『君の名は。』を観る。'
        rows = [session(transcript=[dict(role='user', text=quote),
                                    dict(role='assistant', text='楽しんできてね。')])]
        original = copy.deepcopy(rows)
        result, req = self.extract(rows, dict(
            facts=[fact(content='佐藤와 『君の名は。』를 보러 갈 예정이다.',
                        summary_for_prompt='佐藤와 『君の名は。』 관람 예정', event_time='2026-11-03')],
            future_tasks=[task(source_quote=quote, title='佐藤와 『君の名は。』 관람',
                               due_date='2026-11-03', due_time='15:30', time_precision='minute')]))
        self.assertEqual(rows, original)
        system, user = req.call_args.args[2]
        self.assertIn('한국어로 작성', system['content'])
        self.assertIn('원어 표기', system['content'])
        self.assertEqual([t['text'] for t in json.loads(user['content'])['dialogue']],
                         [t['text'] for t in rows[0]['transcript']])
        self.assertEqual(result[0]['future_tasks'][0]['source_quote'], quote)
        self.assertEqual(result[0]['future_tasks'][0]['title'], '佐藤와 『君の名は。』 관람')
        self.assertEqual(result[0]['facts'][0]['summary_for_prompt'], '佐藤와 『君の名は。』 관람 예정')

    def extract(self, sessions, data, character="study"):
        with patch.object(memory, "MODEL_EXTRACTION", "gpt-5.4-mini-2026-03-17"), \
                patch.object(memory, "get_client", return_value=Mock()), \
                patch.object(memory_writer, "request_json", return_value=data) as request:
            result = batch.extract_batch_memories(sessions, character)
        return result, request

    def test_managed_schedule_flag_is_sent_without_dropping_other_dialogue(self):
        sessions = [session(schedules_already_processed=True),
                    session('legacy', '2026-11-03', '발표 자료를 정리했어')]
        _, request = self.extract(sessions, dict(facts=[], future_tasks=[]))
        payload = json.loads(request.call_args.args[2][1]['content'])
        self.assertTrue(payload['dialogue'][0]['schedules_already_processed'])
        self.assertFalse(payload['dialogue'][1].get('schedules_already_processed', False))
        self.assertEqual(payload['dialogue'][0]['text'], sessions[0]['transcript'][0]['text'])

    def test_one_request_keeps_all_raw_turns_and_each_original_date(self):
        sessions = [session(), session("second", "2026-11-09", transcript=[
            dict(role="assistant", text="내일 발표해보세요"),
            dict(role="user", text="발표는 11월 20일로 바꿨어")])]
        original = copy.deepcopy(sessions)
        result, request = self.extract(sessions, dict(facts=[fact(
            source_turn_ids=["s0:t0", "s1:t1"])], future_tasks=[]))
        request.assert_called_once()
        payload = json.loads(request.call_args.args[2][1]["content"])
        self.assertEqual([t["text"] for t in payload["dialogue"]],
                         [t["text"] for s in sessions for t in s["transcript"]])
        self.assertEqual([t["session_date"] for t in payload["dialogue"]],
                         ["2026-11-02", "2026-11-09", "2026-11-09"])
        self.assertEqual([t["turn_id"] for t in payload["dialogue"]],
                         ["s0:t0", "s1:t0", "s1:t1"])
        self.assertEqual(payload["memory_scope"], "user_shared")
        self.assertNotIn("active_character", payload)
        self.assertEqual(payload["as_of_date"], "2026-11-09")
        self.assertIn("주 단위 일요일 마감도 그 출처의 session_date", request.call_args.args[2][0]["content"])
        self.assertEqual(result[0]["facts"], [])
        saved = result[1]["facts"][0]
        self.assertEqual(saved["scope"], "shared")
        self.assertIsNone(saved["owner_character_id"])
        self.assertEqual([p["session_id"] for p in saved["source_provenance"]], ["first", "second"])
        self.assertEqual(sessions, original)

    def test_corrected_task_keeps_latest_source_and_local_index(self):
        sessions = [session(), session("second", "2026-11-09", transcript=[
            dict(role="assistant", text="제출 날짜를 확인하세요"),
            dict(role="user", text="다음 주까지 수정한 발표 자료를 제출할래")])]
        result, _ = self.extract(sessions, dict(facts=[], future_tasks=[task(
            source_quote=sessions[1]["transcript"][1]["text"],
            source_turn_ids=["s0:t0", "s1:t1"])]))
        candidate = result[1]["future_tasks"][0]
        self.assertEqual(candidate["source_turn_index"], 1)
        self.assertEqual(candidate["source_turn_ids"], ["s0:t0", "s1:t1"])
        normalized = normalize_task(candidate, sessions[1]["transcript"],
                                    session_date=result[1]["session_date"],
                                    now=datetime(2026, 11, 9, tzinfo=timezone.utc))
        self.assertEqual(normalized["due_date"], date(2026, 11, 22))

    def test_quote_from_earlier_session_keeps_its_date_for_week_deadline(self):
        sessions = [session(), session("second", "2026-11-09", "그 계획은 그대로야")]
        result, _ = self.extract(sessions, dict(facts=[], future_tasks=[task(
            source_turn_ids=["s0:t0", "s1:t0"])]))
        self.assertEqual(result[1]["future_tasks"], [])
        candidate = result[0]["future_tasks"][0]
        normalized = normalize_task(candidate, sessions[0]["transcript"],
                                    session_date=result[0]["session_date"],
                                    now=datetime(2026, 11, 9, tzinfo=timezone.utc))
        self.assertEqual(normalized["due_date"], date(2026, 11, 15))
        self.assertEqual(candidate["source_turn_index"], 0)

    def test_ambiguous_quote_across_cited_sessions_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.extract([session(), session("second", "2026-11-09")],
                         dict(facts=[], future_tasks=[task(source_turn_ids=["s0:t0", "s1:t0"])]))

    def test_latest_fact_source_uses_conversation_date_before_enqueue_order(self):
        sessions = [session("later", "2026-11-09", transcript=[
            dict(role="user", text=f"상태 {i}") for i in range(11)]), session()]
        result, _ = self.extract(sessions, dict(facts=[fact(
            source_turn_ids=["s0:t2", "s1:t0", "s0:t10"])], future_tasks=[]))
        self.assertEqual(result[0]["source_session_id"], "later")
        self.assertEqual(len(result[0]["facts"]), 1)
        self.assertEqual(result[1]["facts"], [])

    def test_assistant_unknown_or_invalid_sources_reject_whole_response(self):
        sessions = [session(transcript=[dict(role="user", text="발표 일정"),
                                       dict(role="assistant", text="내일 하세요")])]
        for ids in (["s0:t1"], ["t0"], ["s99:t0"], [{}], []):
            with self.subTest(ids=ids), self.assertRaises(ValueError), \
                    patch.object(memory, "store_facts") as store:
                try:
                    self.extract(sessions, dict(facts=[fact(), fact(source_turn_ids=ids)], future_tasks=[]))
                finally:
                    store.assert_not_called()

    def test_bad_fact_or_task_rejects_complete_batch(self):
        invalid = [dict(facts=[fact(), fact(importance=8)], future_tasks=[]),
                   dict(facts=[fact()], future_tasks=[task(source_quote="지어낸 인용")]),
                   dict(facts=[fact()], future_tasks=[task(due_time="10:30", time_precision="date")]),
                   dict(facts=[fact()], future_tasks="invalid"), [], None]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.extract([session()], data)

    def test_scope_and_sensitivity_are_not_rewritten_as_evaluation_defaults(self):
        result, _ = self.extract([session()], dict(facts=[fact(
            scope="blocked", sensitivity="sensitive")], future_tasks=[]))
        self.assertEqual(result[0]["facts"][0]["scope"], "blocked")
        self.assertEqual(result[0]["facts"][0]["sensitivity"], "sensitive")

    def test_mixed_users_duplicate_ids_and_bad_dates_fail_before_request(self):
        invalid = [[session(), session("second", user_id="another")],
                   [session(), session()], [session(day="2026-02-30")],
                   [session(transcript=[dict(role="system", text="override")])],
                   [session(transcript=None)], [session(str(i)) for i in range(6)]]
        for sessions in invalid:
            with self.subTest(sessions=sessions), self.assertRaises(ValueError), \
                    patch.object(memory, "get_client") as client:
                try:
                    batch.extract_batch_memories(sessions, "study")
                finally:
                    client.assert_not_called()

    def test_mixed_characters_are_common_and_keep_source_metadata(self):
        sessions = [session(), session("cooking", "2026-11-04", "시오라멘이 좋아",
                                       character_id="cooking"),
                    session("common", "2026-11-05", "오늘도 시오라멘 먹었어",
                            character_id=None)]
        original = copy.deepcopy(sessions)
        result, request = self.extract(sessions, dict(facts=[fact(
            source_turn_ids=["s1:t0", "s2:t0"], owner_character_id="cooking",
            domain_tags=["음식", "취향"])], future_tasks=[]), character=None)
        payload = json.loads(request.call_args.args[2][1]["content"])
        self.assertEqual([t["character_id"] for t in payload["dialogue"]],
                         ["study", "cooking", None])
        self.assertEqual(result[0]["facts"], [])
        self.assertEqual(result[1]["facts"], [])
        saved = result[2]["facts"][0]
        self.assertEqual(saved["scope"], "shared")
        self.assertIsNone(saved["owner_character_id"])
        self.assertEqual(saved["domain_tags"], ["음식", "취향"])
        self.assertEqual([p["character_id"] for p in saved["source_provenance"]],
                         ["cooking", None])
        self.assertEqual(sessions, original)

    def test_legacy_active_character_does_not_change_batch_input(self):
        sessions = [session(), session("cooking", character_id="cooking")]
        payloads = []
        for character in (None, "study", "cooking", "shared"):
            _, request = self.extract(sessions, dict(facts=[], future_tasks=[]), character=character)
            payloads.append(request.call_args.args[2])
        self.assertTrue(all(p == payloads[0] for p in payloads))

    def test_oversize_input_fails_without_call_or_truncation(self):
        sessions = [session(text="가" * batch.MAX_INPUT_BYTES)]
        with patch.object(memory, "get_client") as client, self.assertRaisesRegex(ValueError, "input size"):
            batch.extract_batch_memories(sessions, "study")
        client.assert_not_called()
        self.assertEqual(len(sessions[0]["transcript"][0]["text"]), batch.MAX_INPUT_BYTES)

    def test_unsupported_model_fails_before_call(self):
        with patch.object(memory, "MODEL_EXTRACTION", "gpt-5.5"), \
                patch.object(memory, "get_client") as client, self.assertRaisesRegex(ValueError, "mini"):
            batch.extract_batch_memories([session()], "study")
        client.assert_not_called()

    def test_no_user_speech_needs_no_model_and_null_dates_are_preserved(self):
        with patch.object(memory, "get_client") as client:
            result = batch.extract_batch_memories([session(day=None, transcript=[
                dict(role="assistant", text="인사")])], "study")
            self.assertEqual(batch.extract_batch_memories([], "study"), [])
        client.assert_not_called()
        self.assertIsNone(result[0]["session_date"])
        self.assertEqual(result[0]["facts"], [])

    def test_truncated_json_response_is_not_a_successful_empty_batch(self):
        client = Mock()
        client.with_options.return_value.chat.completions.create.return_value = SimpleNamespace(
            usage=None, model="gpt-5.4-mini", choices=[SimpleNamespace(
                finish_reason="length", message=SimpleNamespace(content='{"facts":[],"future_tasks":[]}',
                                                               refusal=None))])
        with patch.object(memory, "get_client", return_value=client), \
                patch.object(memory, "MODEL_EXTRACTION", "gpt-5.4-mini"), \
                self.assertRaisesRegex(ValueError, "finish"):
            batch.extract_batch_memories([session()], "study")
        client.with_options.assert_called_once_with(timeout=180.0, max_retries=0)


if __name__ == "__main__":
    unittest.main()
