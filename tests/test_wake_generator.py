import asyncio
import json
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from openai import OpenAIError

from server import wake_generator as generator


class WakeGeneratorTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "OPENAI_API_KEY": "fake-secret", "MINDMATE_WAKE_MODEL": "",
        }))
        self.client = self.enterContext(patch.object(generator, "AsyncOpenAI"))
        self.parse = AsyncMock()
        self.client.return_value.__aenter__.return_value.responses.parse = self.parse

    def propose(self, aliases):
        self.parse.return_value = SimpleNamespace(
            status="completed", output_parsed=generator._Suggestions(aliases=aliases)
        )

    async def test_one_bounded_request_with_only_robot_name(self):
        self.propose(["형쥬야", "형주야", "형쭈야", "형쥬야"])
        result = await generator.generate_wake_aliases("형주")
        self.assertEqual(result, ["형쥬야", "형쭈야"])
        self.parse.assert_awaited_once()
        args = self.parse.call_args.kwargs
        self.assertEqual(json.loads(args["input"]), {"robot_name": "형주"})
        self.assertEqual(args["model"], "gpt-5.4-mini")
        self.assertNotIn("fake-secret", str(args))
        self.assertFalse(args["store"])
        self.assertIs(args["text_format"], generator._Suggestions)
        self.assertEqual(self.client.call_args.kwargs["max_retries"], 0)
        self.assertLessEqual(self.client.call_args.kwargs["timeout"], 15)

    async def test_liaison_and_distinct_ranked_candidates(self):
        self.propose(["진석", "진석아", "진서가", "진서기", "진석이", "진서가", "진스기",
                      "진서", "진서기야", "진성아", "정석아", "친쓰가", "진써카"])
        self.assertEqual(await generator.generate_wake_aliases("진석"),
                         ["진서가", "진서기", "진석이", "진스기"])
        self.propose(["진서기야", "진서기", "진석이야", "진서가", "진스기"])
        self.assertEqual(await generator.generate_wake_aliases("진석이"), ["진서기야", "진서기"])

    async def test_reject_other_names_words_short_fragments_and_unsafe_text(self):
        self.propose(["현주야", "형수야", "형주", "형", "형쥬", "여보세요", "말해줘",
                      "형 주야", "형쥬야\n", "형쥬야!", "형쥬야/형주", "형쥬야" * 10, "형쥬야"])
        self.assertEqual(await generator.generate_wake_aliases("형주"), ["형쥬야"])

    async def test_cap_after_filtering(self):
        ranked = ["진서가", "진서기", "진석이", "진스가", "진스기", "찐서가", "진써가",
                  "진서까", "진서카"]
        self.propose(["진석", "아무거나", "진서가", *ranked])
        self.assertEqual(await generator.generate_wake_aliases("진석"), ranked[:8])

    async def test_weak_initial_h_only_for_exact_vocative(self):
        self.propose(["영주야", "영주", "영쥬야", "영주약", "영주이", "영수야", "연주야"])
        self.assertEqual(await generator.generate_wake_aliases("형주"), ["영주야"])
        self.propose(["연석아", "연석이", "연서가"])
        self.assertEqual(await generator.generate_wake_aliases("현석"), ["연석아"])
        self.propose(["아늘아"])
        self.assertEqual(await generator.generate_wake_aliases("하늘"), [])

    async def test_valid_empty_result_and_model_override(self):
        self.propose([])
        with patch.dict(os.environ, {"MINDMATE_WAKE_MODEL": "  configured  "}):
            self.assertEqual(await generator.generate_wake_aliases("나비"), [])
        self.assertEqual(self.parse.call_args.kwargs["model"], "configured")

    async def test_missing_key_or_invalid_name_never_requests(self):
        for name in ["", "가", "가" * 13, "형 주", "형주\n", "형주!", "abc", None]:
            with self.subTest(name=name), self.assertRaises(generator.WakeGenerationError):
                await generator.generate_wake_aliases(name)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "  "}):
            with self.assertRaises(generator.WakeGenerationError):
                await generator.generate_wake_aliases("진석")
        self.client.assert_not_called()

    async def test_refusal_and_partial_results_are_failures(self):
        for status, value in [("completed", None),
                              ("incomplete", generator._Suggestions(aliases=["진서기"]))]:
            self.parse.return_value = SimpleNamespace(status=status, output_parsed=value)
            with self.subTest(status=status), self.assertRaises(generator.WakeGenerationError):
                await generator.generate_wake_aliases("진석")

    async def test_failures_are_redacted_and_cancellation_propagates(self):
        for kind in [TimeoutError, OpenAIError, ValueError]:
            self.parse.side_effect = kind("private-upstream-text")
            with self.subTest(error=kind), self.assertRaises(generator.WakeGenerationError) as err:
                await generator.generate_wake_aliases("진석")
            self.assertNotIn("private-upstream-text", str(err.exception))
            self.assertNotIn("진석", str(err.exception))
        self.parse.side_effect = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await generator.generate_wake_aliases("진석")
