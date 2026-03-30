import unittest

from LTM.app.services.ltm_orchestrator import extract_and_store_ltm


class FakeCandidateExtractor:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def __call__(self, *, user_id, user_utterance, recent_context):
        self.calls.append(
            {
                "user_id": user_id,
                "user_utterance": user_utterance,
                "recent_context": recent_context,
            }
        )
        return self.payload


class FakeDedupEvaluator:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def __call__(self, *, user_id, memory_candidates, existing_memories):
        self.calls.append(
            {
                "user_id": user_id,
                "memory_candidates": memory_candidates,
                "existing_memories": existing_memories,
            }
        )
        return self.payload


class FakeRepository:
    def __init__(self, existing_memories):
        self.existing_memories = existing_memories
        self.find_calls = []
        self.applied_writes = []

    async def find_existing_memories(self, *, user_id, memory_candidates):
        self.find_calls.append(
            {
                "user_id": user_id,
                "memory_candidates": memory_candidates,
            }
        )
        return self.existing_memories

    async def apply_writes(self, *, writes):
        self.applied_writes.append(writes)


class LTMOrchestratorTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_empty_when_no_user_utterance_exists(self):
        candidate_extractor = FakeCandidateExtractor(payload={"memory_candidates": []})
        dedup_evaluator = FakeDedupEvaluator(payload={"results": []})
        repository = FakeRepository(existing_memories=[])

        result = await extract_and_store_ltm(
            user_id="user_123",
            source_interaction_id="int_000",
            chat_history=["AI: hello there"],
            memory_candidate_extractor=candidate_extractor,
            memory_dedup_evaluator=dedup_evaluator,
            ltm_repository=repository,
        )

        self.assertIsNone(result["latest_user_utterance"])
        self.assertEqual(result["writes"], [])
        self.assertEqual(candidate_extractor.calls, [])
        self.assertEqual(repository.applied_writes, [])

    async def test_skips_storage_when_no_memory_candidates_are_found(self):
        candidate_extractor = FakeCandidateExtractor(payload={"memory_candidates": []})
        dedup_evaluator = FakeDedupEvaluator(payload={"results": []})
        repository = FakeRepository(existing_memories=[])

        result = await extract_and_store_ltm(
            user_id="user_123",
            source_interaction_id="int_001",
            chat_history=["User: 오늘 날씨 어때?", "AI: 맑아요."],
            memory_candidate_extractor=candidate_extractor,
            memory_dedup_evaluator=dedup_evaluator,
            ltm_repository=repository,
        )

        self.assertEqual(result["memory_candidates"], [])
        self.assertEqual(result["writes"], [])
        self.assertEqual(repository.find_calls, [])
        self.assertEqual(repository.applied_writes, [])

    async def test_orchestrates_candidate_dedup_and_persistence(self):
        candidate_extractor = FakeCandidateExtractor(
            payload={
                "memory_candidates": [
                    {
                        "category": "preference",
                        "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                        "keywords": ["매운 음식", "음식 취향"],
                        "confidence": 0.91,
                        "reason": "지속적 선호 정보",
                    }
                ]
            }
        )
        dedup_evaluator = FakeDedupEvaluator(
            payload={
                "results": [
                    {
                        "candidate_index": 0,
                        "decision": "insert",
                        "matched_memory_id": None,
                        "supersedes_memory_id": None,
                        "reason": "새 기억 저장",
                    }
                ]
            }
        )
        repository = FakeRepository(existing_memories=[])

        result = await extract_and_store_ltm(
            user_id="user_123",
            source_interaction_id="int_002",
            chat_history=[
                "User: 나 매운 음식 잘 못 먹어",
                "AI: 알겠어요. 순한 메뉴를 추천할게요.",
            ],
            memory_candidate_extractor=candidate_extractor,
            memory_dedup_evaluator=dedup_evaluator,
            ltm_repository=repository,
            recent_context_items=4,
        )

        self.assertEqual(result["latest_user_utterance"], "나 매운 음식 잘 못 먹어")
        self.assertEqual(result["writes"][0]["action"], "insert")
        self.assertEqual(
            repository.applied_writes[0][0]["document"]["normalized_fact"],
            "사용자는 매운 음식을 잘 못 먹는다",
        )
        self.assertEqual(
            candidate_extractor.calls[0]["recent_context"],
            ["나 매운 음식 잘 못 먹어"],
        )


if __name__ == "__main__":
    unittest.main()
