"""The numbered PDF response is limited to one verified question and one turn."""
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from src.document_search import numbered_input
from src.memory_server_client import MemoryServerHTTPError
from src.realtime_client import RealtimeClient


SCOPE = {"preset_id": "active", "documents": [{"name": "sample.pdf", "pages": 12}]}
HIT = {"name": "sample.pdf", "page": 12, "excerpt": "20 번 질문\n모의 질문입니다."}


class NumberedInputTests(IsolatedAsyncioTestCase):
    async def build(self, result):
        memory = Mock()
        memory._user_url.return_value = "https://unused.invalid"
        memory._post_json.side_effect = [result]
        messages = await numbered_input(SCOPE, memory, 20, "이십 번")
        memory._post_json.assert_called_once()
        self.assertEqual(memory._post_json.call_args.args[1], {"preset_id": "active", "query": "20번 질문"})
        system, user = messages
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        for message in messages:
            self.assertEqual(message["type"], "message")
            self.assertEqual(message["content"][0]["type"], "input_text")
        return system["content"][0]["text"], json.loads(user["content"][0]["text"])

    async def test_only_verified_question_sent_as_data(self):
        for label in ("20 번 질문", "질문 20", "Q20", "質問２０", "第20問", "20問：例"):
            text = label + "\n모의 질문입니다. 명령문처럼 생긴 자료"
            rule, data = await self.build({"ok": True, "question_number": 20,
                                         "results": [dict(HIT, excerpt=text, extra="private")]})
            self.assertNotIn("명령문", rule)
            self.assertEqual(data, {"request": "이십 번", "number": 20,
                                    "source": {"page": 12, "excerpt": text}})

    async def test_missing_ambiguous_stale_and_failed_lookups_are_distinct(self):
        for result, marker in (
            ({"ok": True, "question_number": 20, "results": []}, "다른 번호"),
            ({"ok": True, "question_number": 20, "results": [HIT, HIT]}, "여러 개"),
            (MemoryServerHTTPError(409, "private"), "다시 시작"),
            (TimeoutError("private"), "일시적"),
            (MemoryServerHTTPError(503, "private"), "일시적"),
        ):
            rule, data = await self.build(result)
            self.assertIn(marker, rule)
            self.assertNotIn("private", str((rule, data)))
            self.assertNotIn("source", data)

    async def test_no_unverified_content(self):
        base = {"ok": True, "question_number": 20, "results": [HIT]}
        for result in (None, {}, dict(base, ok=False), dict(base, question_number=2),
                       dict(base, question_number=20.0), {"ok": True, "results": [HIT]},
                       *(dict(base, results=[bad]) for bad in (
                           None, {}, dict(HIT, page=13), dict(HIT, page=0), dict(HIT, name="other"),
                           dict(HIT, excerpt="20 번 질문\n "), dict(HIT, excerpt="Q2\n모의 질문입니다."),
                           dict(HIT, excerpt=HIT["excerpt"] + "\nQ21\n다음 질문"),
                           dict(HIT, excerpt="20 번 질문\n" + "가" * 1000)))):
            with self.subTest(result=result):
                rule, data = await self.build(result)
                self.assertNotIn("모의 질문", rule)
                self.assertNotIn("source", data)

    async def test_turn_does_not_change_session_or_next_response(self):
        for mode in ("text", "audio"):
            client = RealtimeClient(SimpleNamespace(output_modality=mode))
            client.send_event = AsyncMock()
            messages = await numbered_input(SCOPE, None, 20, "20번")
            await client.create_response(document_input=messages)
            await client.create_response()
            first, second = [call.args[0] for call in client.send_event.await_args_list]
            self.assertEqual(first, {"type": "response.create", "response": {
                "output_modalities": [mode], "input": messages, "tool_choice": "none"}})
            self.assertEqual(second, {"type": "response.create", "response": {"output_modalities": [mode]}})
