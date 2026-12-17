import asyncio
import json
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from openai import OpenAIError

from server import instruction_writer as writer
from src.session_prompt import build_instructions


class InstructionWriterTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "server-credential",
                                                 "MINDMATE_INSTRUCTION_MODEL": ""}))
        self.client = self.enterContext(patch.object(writer, "AsyncOpenAI"))
        self.parse = AsyncMock()
        self.client.return_value.__aenter__.return_value.responses.parse = self.parse
        self.fields = dict(robot_name="하루", user_name="민서", purpose="대화 상대",
                           additional="\"반말\"을 써 줘.\n회사 이야기는 묻기 전엔 빼 줘.")

    async def test_four_fields_only_and_realtime_prompt(self):
        persona = "반말로 답한다. 사용자가 직접 물어볼 때만 회사 이야기를 한다."
        self.parse.return_value = SimpleNamespace(status="completed",
                                                  output_parsed=writer._Draft(persona=f" {persona}\n"))
        result = await writer.generate_instructions(**self.fields)
        self.assertEqual(result, persona)
        self.parse.assert_awaited_once()
        args = self.parse.call_args.kwargs
        self.assertEqual(json.loads(args["input"]), self.fields)
        self.assertNotIn("server-credential", str(args))
        self.assertNotIn(self.fields["additional"], args["instructions"])
        self.assertFalse(args["store"])
        self.assertEqual(args["model"], "gpt-5.5")
        self.assertEqual(self.client.call_args.kwargs["max_retries"], 0)
        prompt, _ = build_instructions({"user": {"user_name": "민서", "robot_name": "하루",
                                                 "persona": result}})
        self.assertIn(persona, prompt)
        self.assertIn("하루", prompt)
        self.assertIn("민서", prompt)
        self.assertNotIn("캡스톤", prompt)

    async def test_draft_guide_scopes_roles_and_keeps_explicit_address_in_user_input(self):
        fields = dict(self.fields, purpose="수학 공부와 일정 관리",
                      additional="반말로 해 줘. 퀴즈를 시작할 때만 '대장'이라고 불러 줘.")
        draft = "반말로 답한다. 퀴즈를 시작할 때만 '대장'이라고 부른다."
        self.parse.return_value = SimpleNamespace(status="completed", output_parsed=writer._Draft(persona=draft))
        self.assertEqual(await writer.generate_instructions(**fields), draft)
        request = self.parse.call_args.kwargs
        self.assertEqual(json.loads(request["input"]), fields)
        guide = request["instructions"]
        for field in fields.values():
            self.assertNotIn(field, guide)
        for rule in ("화자 이름", "직접 지정한 역할극, 호칭", "질문의 주제", "무관한 일정", "시간대"):
            self.assertIn(rule, guide)
        self.assertNotIn("첫 문장에", guide)

    async def test_document_guide_extends_voice_rules_without_exposing_samples_as_instructions(self):
        samples = [{"name": "sample.pdf", "sample": "시험 자료에서만 볼 수 있는 문구"}]
        self.parse.return_value = SimpleNamespace(status="completed",
                                                  output_parsed=writer._Draft(persona="한 문항씩 묻는다."))
        with patch("server.instruction_documents.document_overview", new=AsyncMock(return_value=samples)):
            await writer.generate_instructions(**self.fields, documents=[{}], use_memory=False)
        request = self.parse.call_args.kwargs
        self.assertEqual(json.loads(request["input"]), dict(self.fields, documents=samples, use_memory=False))
        self.assertNotIn(samples[0]["sample"], request["instructions"])
        self.assertIn(writer._GUIDE, request["instructions"])
        self.assertIn("개인 기억 사용이 꺼져 있다면", request["instructions"])

    async def test_missing_key_does_not_request(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": " "}):
            with self.assertRaises(HTTPException) as err:
                await writer.generate_instructions(**self.fields)
        self.assertEqual(err.exception.status_code, 503)
        self.client.assert_not_called()

    async def test_no_partial_draft_or_truncated_exclusions(self):
        for status, value in [("completed", None), ("incomplete", "unfinished"),
                              ("completed", ""), ("completed", "\x00"), ("completed", "🌟" * 1001),
                              ("completed", "가" * 2001)]:
            with self.subTest(status=status, length=len(value or "")):
                draft = writer._Draft(persona=value) if value is not None else None
                self.parse.return_value = SimpleNamespace(status=status, output_parsed=draft)
                with self.assertRaises(HTTPException) as err:
                    await writer.generate_instructions(**self.fields)
                self.assertEqual(err.exception.status_code, 502)

    async def test_errors_never_echo_the_request_and_cancellation_propagates(self):
        for error, code in [(TimeoutError, 504), (OpenAIError, 502), (ValueError, 502)]:
            self.parse.side_effect = error("private-text")
            with self.assertRaises(HTTPException) as err:
                await writer.generate_instructions(**self.fields)
            self.assertEqual(err.exception.status_code, code)
            self.assertNotIn("private-text", str(err.exception))
        self.parse.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await writer.generate_instructions(**self.fields)
