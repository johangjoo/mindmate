"""Exercise PDF routing through the voice session, without devices or network."""
import asyncio
import base64
import json
import time
import unittest
from unittest.mock import ANY, AsyncMock, Mock, call, patch

from test_farewell_session import FakeAudio, FakeClient, until
from console_session import run_console_session
from gesture_input import GestureInput


OWNER = "https://unused.invalid/users/mock"
SCOPE = {"preset_id": "b61a856d-30f1-4fd9-b918-c36f87a93a01", "use_memory": False,
         "documents": [{"name": "test.pdf", "pages": 12}]}
TWENTY = "これは合成の質問ですか？"
ONE = "一つ目のテスト質問ですか？"


def hit(number, text):
    return {"ok": True, "question_number": number, "results": [
        {"name": "test.pdf", "page": 12, "excerpt": f"{number} 번 질문\n{text}"}]}


def search(query):
    return call(OWNER + "/instructions/search", {"preset_id": SCOPE["preset_id"], "query": query},
                timeout_seconds=ANY)


def done(rid, *outputs):
    return {"type": "response.done", "response": {"id": rid, "status": "completed", "output": list(outputs)}}


class DocumentTurnTests(unittest.IsolatedAsyncioTestCase):
    async def session(self, *events, results=(), scope=SCOPE, initial_text=None, ui=None):
        client, controls = FakeClient(), asyncio.Queue()
        memory = Mock(enabled=True)
        memory._user_url.return_value = OWNER
        memory._post_json.side_effect = results

        async def receive(handler):
            for event in events:
                if isinstance(event, str):
                    event = {"type": "conversation.item.input_audio_transcription.completed", "transcript": event}
                await handler(event)
            await controls.put("sleep")
            await asyncio.Event().wait()

        client.receive_forever = receive
        with patch("console_session.poll_console_command", return_value=None), patch("builtins.print"), \
                patch("console_session.UsageRecorder", return_value=Mock(close=AsyncMock())):
            result = await asyncio.wait_for(run_console_session(
                client, FakeAudio(), 60, False, memory_server_client=memory, document_scope=scope,
                initial_text=initial_text, session_control=controls, ui=ui), 3)
        self.assertEqual(result[0], "sleep")
        self.turns = result[1]
        self.posts = memory._post_json.call_args_list
        self.responses = client.create_response.await_args_list
        self.sent = client.send_event.await_args_list

    def document_input(self, index):
        request = self.responses[index].kwargs["document_input"]
        self.assertIsInstance(request, list)
        self.assertEqual([item["role"] for item in request], ["system", "user"])
        return json.dumps(request, ensure_ascii=False)

    async def test_consecutive_voice_numbers_include_single_digit_and_isolate_sources(self):
        await self.session("20번", done("first"), "1", done("second"),
                           results=[hit(20, TWENTY), hit(1, ONE)])
        self.assertEqual(self.posts, [search("20번 질문"), search("1번 질문")])
        self.assertEqual(len(self.responses), 2)
        first, second = self.document_input(0), self.document_input(1)
        self.assertIn(TWENTY, first)
        self.assertNotIn(ONE, first)
        self.assertIn(ONE, second)
        self.assertNotIn(TWENTY, second)
        self.assertEqual(self.turns, [{"role": "user", "text": "20번"}, {"role": "user", "text": "1"}])
        self.assertNotIn(TWENTY, str(self.sent))
        self.assertNotIn(ONE, str(self.sent))

    async def test_repeated_question_after_done_checks_again_and_keeps_each_request(self):
        ui = Mock(state={"wake_label": "하늘아"}, **{"take_character_request.return_value": None})
        await self.session("하늘아, 20번", done("first"), "하늘아, 20번", done("second"), ui=ui,
                           results=[TimeoutError(), hit(20, TWENTY)])
        self.assertEqual(self.posts, [search("20번 질문")] * 2)
        self.assertNotIn(TWENTY, self.document_input(0))
        self.assertIn(TWENTY, self.document_input(1))
        self.assertEqual(self.turns, [{"role": "user", "text": "하늘아, 20번"}] * 2)

    async def test_typed_number_is_normalized_without_rewriting_the_user_turn(self):
        await self.session(initial_text="20번으로 해줘", results=[hit(20, TWENTY)])
        self.assertEqual(self.posts, [search("20번 질문")])
        self.assertEqual(len(self.responses), 1)
        self.assertIn(TWENTY, self.document_input(0))
        self.assertEqual(self.turns, [{"role": "user", "text": "20번으로 해줘"}])
        self.assertNotIn(TWENTY, str(self.sent))

    async def test_question_after_gesture_waits_for_cancelled_response_and_keeps_source(self):
        client, audio, gesture = FakeClient(), FakeAudio(), GestureInput()
        gesture.start, gesture.close = Mock(), Mock()
        memory = Mock(enabled=True)
        memory._user_url.return_value = OWNER
        memory._post_json.return_value = hit(20, TWENTY)
        with patch("console_session.poll_console_command", return_value=None), patch("builtins.print"), \
                patch("console_session.UsageRecorder", return_value=Mock(close=AsyncMock())):
            session = asyncio.create_task(run_console_session(
                client, audio, 60, False, gesture_input=gesture, memory_server_client=memory,
                document_scope=SCOPE))
            try:
                client.events.put_nowait({"type": "response.created", "response": {"id": "prior"}})
                client.events.put_nowait({"type": "response.output_audio.delta", "response_id": "prior",
                                          "item_id": "old", "content_index": 0,
                                          "delta": base64.b64encode(b"0000").decode()})
                await until(lambda: audio.buffered > 0)
                gesture.events.put(time.monotonic())
                await until(lambda: client.truncate_conversation_item.await_count)
                client.events.put_nowait({"type": "conversation.item.input_audio_transcription.completed",
                                          "transcript": "20번"})
                await asyncio.wait_for(client.events.join(), 2)
                client.create_response.assert_not_awaited()
                client.events.put_nowait(done("prior"))
                await asyncio.wait_for(client.events.join(), 2)
                client.create_response.assert_awaited_once()
                self.responses = client.create_response.await_args_list
                self.assertIn(TWENTY, self.document_input(0))
            finally:
                session.cancel()
                await asyncio.gather(session, return_exceptions=True)

    async def test_wrong_question_never_reaches_the_response_or_transcript(self):
        await self.session("20번", results=[hit(1, ONE)])
        self.assertEqual(self.posts, [search("20번 질문")])
        self.assertNotIn(ONE, str((self.turns, self.sent, self.responses)))

    async def test_ordinary_request_still_uses_the_model_selected_document_tool(self):
        query = "면접 준비 사항"
        tool = {"type": "function_call", "name": "search_documents", "call_id": "lookup",
                "arguments": json.dumps({"query": query})}
        result = {"ok": True, "results": [{"name": "test.pdf", "page": 2, "excerpt": "모의 근거"}]}
        await self.session("면접 준비 방법을 설명해 줘", done("lookup-turn", tool), results=[result])
        self.assertEqual(self.posts, [search(query)])
        self.assertEqual(self.responses, [call(), call()])
        output = self.sent[0].args[0]["item"]
        self.assertEqual(output["type"], "function_call_output")
        self.assertEqual(output["call_id"], "lookup")
        self.assertEqual(json.loads(output["output"]), result)

    async def test_no_document_preserves_normal_turns_and_the_single_character_filter(self):
        await self.session("20번", done("first"), "1", scope=None)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.responses, [call()])
        self.assertEqual(self.turns, [{"role": "user", "text": "20번"}])
