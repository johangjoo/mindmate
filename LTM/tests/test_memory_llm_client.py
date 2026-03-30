import os
import tempfile
import unittest
from pathlib import Path

from LTM.app.services.memory_llm_client import (
    ClaudeMemoryLLMClient,
    DEFAULT_MEMORY_CANDIDATE_PROMPT_PATH,
    DEFAULT_MEMORY_DEDUP_PROMPT_PATH,
    MemoryLLMClientError,
    OpenAIMemoryLLMClient,
    UrllibJSONTransport,
    build_claude_memory_llm_client,
    build_default_claude_memory_llm_client,
    build_default_openai_memory_llm_client,
    build_openai_memory_llm_client,
    _coerce_json_object,
    load_prompt_text,
)


class FakeTransport:
    def __init__(self, response_payload):
        self.response_payload = response_payload
        self.calls = []

    async def post_json(self, *, url, headers, payload):
        self.calls.append({"url": url, "headers": headers, "payload": payload})
        return self.response_payload


class MemoryLLMClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_openai_client_parses_candidate_response(self):
        transport = FakeTransport(
            response_payload={
                "output": [
                    {
                        "content": [
                            {
                                "type": "output_text",
                                "text": '{"memory_candidates":[{"category":"preference","normalized_fact":"사용자는 매운 음식을 잘 못 먹는다","keywords":["매운 음식"],"confidence":0.9,"reason":"지속적 선호 정보"}]}',
                            }
                        ]
                    }
                ]
            }
        )
        client = OpenAIMemoryLLMClient(
            api_key="test-key",
            candidate_model="gpt-test",
            dedup_model="gpt-test",
            candidate_prompt="candidate prompt",
            dedup_prompt="dedup prompt",
            transport=transport,
        )

        payload = await client.generate_memory_candidates(
            user_id="user_123",
            user_utterance="나는 매운 음식 잘 못 먹어",
            recent_context=["오늘 저녁 뭐 먹지?"],
        )

        self.assertIn("memory_candidates", payload)
        self.assertEqual(transport.calls[0]["payload"]["model"], "gpt-test")

    async def test_claude_client_parses_dedup_response(self):
        transport = FakeTransport(
            response_payload={
                "content": [
                    {
                        "type": "text",
                        "text": '{"results":[{"candidate_index":0,"decision":"duplicate","matched_memory_id":"mem_001","supersedes_memory_id":null,"reason":"동일 기억"}]}',
                    }
                ]
            }
        )
        client = ClaudeMemoryLLMClient(
            api_key="test-key",
            candidate_model="claude-test",
            dedup_model="claude-test",
            candidate_prompt="candidate prompt",
            dedup_prompt="dedup prompt",
            transport=transport,
        )

        payload = await client.evaluate_memory_dedup(
            user_id="user_123",
            memory_candidates=[
                {
                    "category": "preference",
                    "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                    "keywords": ["매운 음식"],
                    "confidence": 0.9,
                    "reason": "지속적 선호 정보",
                }
            ],
            existing_memories=[
                {
                    "memory_id": "mem_001",
                    "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                }
            ],
        )

        self.assertIn("results", payload)
        self.assertEqual(transport.calls[0]["payload"]["model"], "claude-test")

    def test_urllib_transport_exposes_async_interface(self):
        transport = UrllibJSONTransport()
        self.assertTrue(hasattr(transport, "post_json"))

    def test_coerce_json_object_accepts_fenced_json(self):
        payload = _coerce_json_object(
            """```json
            {"memory_candidates": []}
            ```"""
        )

        self.assertEqual(payload, {"memory_candidates": []})

    def test_coerce_json_object_accepts_json_wrapped_with_text(self):
        payload = _coerce_json_object(
            '결과는 아래와 같습니다.\n{"results": []}\n이상입니다.'
        )

        self.assertEqual(payload, {"results": []})

    def test_load_prompt_text_reads_first_code_block(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            prompt_file = Path(temp_dir) / "prompt.md"
            prompt_file.write_text(
                "# title\n\n```text\nhello\nworld\n```\n",
                encoding="utf-8",
            )

            prompt_text = load_prompt_text(prompt_file)

        self.assertEqual(prompt_text, "hello\nworld")

    def test_build_claude_client_uses_prompt_files_and_env_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate_prompt = Path(temp_dir) / "candidate.md"
            dedup_prompt = Path(temp_dir) / "dedup.md"
            candidate_prompt.write_text("```text\ncandidate body\n```", encoding="utf-8")
            dedup_prompt.write_text("```text\ndedup body\n```", encoding="utf-8")

            os.environ["ANTHROPIC_API_KEY"] = "env-key"
            client = build_claude_memory_llm_client(
                candidate_prompt_path=candidate_prompt,
                dedup_prompt_path=dedup_prompt,
                transport=FakeTransport(response_payload={"content": []}),
            )

        self.assertEqual(client.api_key, "env-key")
        self.assertEqual(client.candidate_prompt, "candidate body")
        self.assertEqual(client.dedup_prompt, "dedup body")

    def test_build_claude_client_requires_api_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate_prompt = Path(temp_dir) / "candidate.md"
            dedup_prompt = Path(temp_dir) / "dedup.md"
            candidate_prompt.write_text("```text\ncandidate body\n```", encoding="utf-8")
            dedup_prompt.write_text("```text\ndedup body\n```", encoding="utf-8")

            original_key = os.environ.pop("ANTHROPIC_API_KEY", None)
            try:
                with self.assertRaises(MemoryLLMClientError):
                    build_claude_memory_llm_client(
                        candidate_prompt_path=candidate_prompt,
                        dedup_prompt_path=dedup_prompt,
                    )
            finally:
                if original_key is not None:
                    os.environ["ANTHROPIC_API_KEY"] = original_key

    def test_build_openai_client_uses_prompt_files_and_env_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate_prompt = Path(temp_dir) / "candidate.md"
            dedup_prompt = Path(temp_dir) / "dedup.md"
            candidate_prompt.write_text("```text\ncandidate body\n```", encoding="utf-8")
            dedup_prompt.write_text("```text\ndedup body\n```", encoding="utf-8")

            os.environ["OPENAI_API_KEY"] = "env-key"
            client = build_openai_memory_llm_client(
                candidate_prompt_path=candidate_prompt,
                dedup_prompt_path=dedup_prompt,
                transport=FakeTransport(response_payload={"output": []}),
            )

        self.assertEqual(client.api_key, "env-key")
        self.assertEqual(client.candidate_prompt, "candidate body")
        self.assertEqual(client.dedup_prompt, "dedup body")

    def test_build_openai_client_requires_api_key(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate_prompt = Path(temp_dir) / "candidate.md"
            dedup_prompt = Path(temp_dir) / "dedup.md"
            candidate_prompt.write_text("```text\ncandidate body\n```", encoding="utf-8")
            dedup_prompt.write_text("```text\ndedup body\n```", encoding="utf-8")

            original_key = os.environ.pop("OPENAI_API_KEY", None)
            try:
                with self.assertRaises(MemoryLLMClientError):
                    build_openai_memory_llm_client(
                        candidate_prompt_path=candidate_prompt,
                        dedup_prompt_path=dedup_prompt,
                    )
            finally:
                if original_key is not None:
                    os.environ["OPENAI_API_KEY"] = original_key

    def test_default_prompt_paths_point_to_existing_prompt_files(self):
        self.assertTrue(DEFAULT_MEMORY_CANDIDATE_PROMPT_PATH.exists())
        self.assertTrue(DEFAULT_MEMORY_DEDUP_PROMPT_PATH.exists())

    def test_build_default_claude_client_uses_default_prompt_files(self):
        original_key = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = "env-key"
        try:
            client = build_default_claude_memory_llm_client(
                transport=FakeTransport(response_payload={"content": []})
            )
        finally:
            if original_key is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = original_key

        self.assertIn("memory_candidates", client.candidate_prompt)
        self.assertIn("results", client.dedup_prompt)

    def test_build_default_openai_client_uses_default_prompt_files(self):
        original_key = os.environ.get("OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = "env-key"
        try:
            client = build_default_openai_memory_llm_client(
                transport=FakeTransport(response_payload={"output": []})
            )
        finally:
            if original_key is None:
                os.environ.pop("OPENAI_API_KEY", None)
            else:
                os.environ["OPENAI_API_KEY"] = original_key

        self.assertIn("memory_candidates", client.candidate_prompt)
        self.assertIn("results", client.dedup_prompt)


if __name__ == "__main__":
    unittest.main()
