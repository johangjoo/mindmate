import unittest

from LTM.app.services.ltm_write_payload_service import (
    LTMWritePayloadError,
    build_ltm_write_payload,
)


class LTMWritePayloadServiceTests(unittest.TestCase):
    def test_builds_insert_write(self) -> None:
        payload = build_ltm_write_payload(
            user_id="user_123",
            source_interaction_id="int_001",
            memory_candidates=[
                {
                    "category": "preference",
                    "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                    "keywords": ["매운 음식", "음식 취향"],
                    "confidence": 0.91,
                    "reason": "지속적 선호 정보",
                }
            ],
            dedup_results=[
                {
                    "candidate_index": 0,
                    "decision": "insert",
                    "matched_memory_id": None,
                    "supersedes_memory_id": None,
                    "reason": "새로운 기억",
                }
            ],
        )

        write = payload["writes"][0]
        self.assertEqual(write["action"], "insert")
        self.assertIsNone(write["target_memory_id"])
        self.assertEqual(
            write["document"]["normalized_fact"],
            "사용자는 매운 음식을 잘 못 먹는다",
        )
        self.assertEqual(write["document"]["status"], "active")

    def test_builds_update_write(self) -> None:
        payload = build_ltm_write_payload(
            user_id="user_123",
            source_interaction_id="int_002",
            memory_candidates=[
                {
                    "category": "preference",
                    "normalized_fact": "사용자는 반말을 선호한다",
                    "keywords": ["말투", "반말"],
                    "confidence": 0.88,
                    "reason": "새로운 말투 선호",
                }
            ],
            dedup_results=[
                {
                    "candidate_index": 0,
                    "decision": "update",
                    "matched_memory_id": "mem_002",
                    "supersedes_memory_id": "mem_002",
                    "reason": "기존 기억 갱신",
                }
            ],
        )

        write = payload["writes"][0]
        self.assertEqual(write["action"], "update")
        self.assertEqual(write["target_memory_id"], "mem_002")
        self.assertEqual(write["document"]["supersedes_memory_id"], "mem_002")

    def test_builds_skip_write_for_duplicate(self) -> None:
        payload = build_ltm_write_payload(
            user_id="user_123",
            source_interaction_id="int_003",
            memory_candidates=[
                {
                    "category": "preference",
                    "normalized_fact": "사용자는 존댓말을 선호한다",
                    "keywords": ["말투", "존댓말"],
                    "confidence": 0.86,
                    "reason": "기존 기억과 동일",
                }
            ],
            dedup_results=[
                {
                    "candidate_index": 0,
                    "decision": "duplicate",
                    "matched_memory_id": "mem_010",
                    "supersedes_memory_id": None,
                    "reason": "중복 기억",
                }
            ],
        )

        write = payload["writes"][0]
        self.assertEqual(write["action"], "skip")
        self.assertEqual(write["target_memory_id"], "mem_010")
        self.assertIsNone(write["document"])

    def test_raises_when_decision_is_missing(self) -> None:
        with self.assertRaises(LTMWritePayloadError):
            build_ltm_write_payload(
                user_id="user_123",
                source_interaction_id="int_004",
                memory_candidates=[
                    {
                        "category": "preference",
                        "normalized_fact": "사용자는 커피를 좋아한다",
                        "keywords": ["커피"],
                        "confidence": 0.8,
                        "reason": "선호 정보",
                    }
                ],
                dedup_results=[],
            )

    def test_raises_when_dedup_candidate_index_is_duplicated(self) -> None:
        with self.assertRaises(LTMWritePayloadError):
            build_ltm_write_payload(
                user_id="user_123",
                source_interaction_id="int_005",
                memory_candidates=[
                    {
                        "category": "preference",
                        "normalized_fact": "사용자는 커피를 좋아한다",
                        "keywords": ["커피"],
                        "confidence": 0.8,
                        "reason": "선호 정보",
                    }
                ],
                dedup_results=[
                    {
                        "candidate_index": 0,
                        "decision": "insert",
                        "matched_memory_id": None,
                        "supersedes_memory_id": None,
                        "reason": "새로운 기억",
                    },
                    {
                        "candidate_index": 0,
                        "decision": "duplicate",
                        "matched_memory_id": "mem_001",
                        "supersedes_memory_id": None,
                        "reason": "중복 기억",
                    },
                ],
            )

    def test_raises_when_dedup_candidate_index_is_out_of_range(self) -> None:
        with self.assertRaises(LTMWritePayloadError):
            build_ltm_write_payload(
                user_id="user_123",
                source_interaction_id="int_006",
                memory_candidates=[
                    {
                        "category": "preference",
                        "normalized_fact": "사용자는 커피를 좋아한다",
                        "keywords": ["커피"],
                        "confidence": 0.8,
                        "reason": "선호 정보",
                    }
                ],
                dedup_results=[
                    {
                        "candidate_index": 1,
                        "decision": "insert",
                        "matched_memory_id": None,
                        "supersedes_memory_id": None,
                        "reason": "새로운 기억",
                    }
                ],
            )


if __name__ == "__main__":
    unittest.main()
