import unittest

from LTM.app.repositories.ltm_repository import MongoLTMRepository


class FakeCursor:
    def __init__(self, documents):
        self.documents = documents
        self.limit_value = None

    def limit(self, value):
        self.limit_value = value
        return self

    async def to_list(self, length):
        if self.limit_value is None:
            return list(self.documents[:length])
        return list(self.documents[: min(length, self.limit_value)])


class FakeCollection:
    def __init__(self, documents=None):
        self.documents = documents or []
        self.find_calls = []
        self.insert_calls = []
        self.update_calls = []

    def find(self, query):
        self.find_calls.append(query)

        filtered = []
        for document in self.documents:
            if document.get("user_id") != query.get("user_id"):
                continue
            if document.get("status") != query.get("status"):
                continue

            or_clauses = query.get("$or")
            if not or_clauses:
                filtered.append(document)
                continue

            matched = False
            for clause in or_clauses:
                if "category" in clause:
                    categories = clause["category"]["$in"]
                    if document.get("category") in categories:
                        matched = True
                if "normalized_fact" in clause:
                    normalized_facts = clause["normalized_fact"]["$in"]
                    if document.get("normalized_fact") in normalized_facts:
                        matched = True
                if "keywords" in clause:
                    keywords = clause["keywords"]["$in"]
                    if set(document.get("keywords", [])) & set(keywords):
                        matched = True
            if matched:
                filtered.append(document)

        return FakeCursor(filtered)

    async def insert_one(self, document):
        self.insert_calls.append(document)
        self.documents.append(document)

    async def update_one(self, query, update):
        self.update_calls.append({"query": query, "update": update})
        for document in self.documents:
            if document.get("memory_id") == query.get("memory_id"):
                document.update(update.get("$set", {}))


class MongoLTMRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_finds_existing_memories_by_user_status_and_similarity(self):
        collection = FakeCollection(
            documents=[
                {
                    "memory_id": "mem_001",
                    "user_id": "user_123",
                    "category": "preference",
                    "keywords": ["매운 음식"],
                    "status": "active",
                },
                {
                    "memory_id": "mem_002",
                    "user_id": "user_123",
                    "category": "profile",
                    "keywords": ["이름"],
                    "status": "deleted",
                },
                {
                    "memory_id": "mem_003",
                    "user_id": "user_999",
                    "category": "preference",
                    "keywords": ["매운 음식"],
                    "status": "active",
                },
            ]
        )
        repository = MongoLTMRepository(collection)

        result = await repository.find_existing_memories(
            user_id="user_123",
            memory_candidates=[
                {
                    "category": "preference",
                    "keywords": ["매운 음식", "음식 취향"],
                }
            ],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["memory_id"], "mem_001")

    async def test_apply_writes_inserts_new_document(self):
        collection = FakeCollection()
        repository = MongoLTMRepository(collection)

        result = await repository.apply_writes(
            writes=[
                {
                    "action": "insert",
                    "target_memory_id": None,
                    "document": {
                        "user_id": "user_123",
                        "source_interaction_id": "int_001",
                        "category": "preference",
                        "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                        "keywords": ["매운 음식"],
                        "confidence": 0.9,
                        "status": "active",
                        "supersedes_memory_id": None,
                    },
                    "reason": "새 기억",
                }
            ]
        )

        self.assertEqual(result["inserted_count"], 1)
        self.assertEqual(len(collection.insert_calls), 1)
        self.assertIn("memory_id", collection.insert_calls[0])

    async def test_apply_writes_updates_old_document_and_inserts_new_one(self):
        collection = FakeCollection(
            documents=[
                {
                    "memory_id": "mem_001",
                    "user_id": "user_123",
                    "category": "preference",
                    "normalized_fact": "사용자는 존댓말을 선호한다",
                    "keywords": ["존댓말"],
                    "confidence": 0.8,
                    "status": "active",
                }
            ]
        )
        repository = MongoLTMRepository(collection)

        result = await repository.apply_writes(
            writes=[
                {
                    "action": "update",
                    "target_memory_id": "mem_001",
                    "document": {
                        "user_id": "user_123",
                        "source_interaction_id": "int_002",
                        "category": "preference",
                        "normalized_fact": "사용자는 반말을 선호한다",
                        "keywords": ["반말"],
                        "confidence": 0.92,
                        "status": "active",
                        "supersedes_memory_id": "mem_001",
                    },
                    "reason": "갱신",
                }
            ]
        )

        self.assertEqual(result["inserted_count"], 1)
        self.assertEqual(result["updated_count"], 1)
        self.assertEqual(collection.documents[0]["status"], "updated")
        self.assertEqual(collection.insert_calls[0]["supersedes_memory_id"], "mem_001")
        self.assertEqual(
            collection.update_calls[0]["query"],
            {
                "memory_id": "mem_001",
                "user_id": "user_123",
                "status": "active",
            },
        )

    async def test_apply_writes_skips_duplicate(self):
        collection = FakeCollection()
        repository = MongoLTMRepository(collection)

        result = await repository.apply_writes(
            writes=[
                {
                    "action": "skip",
                    "target_memory_id": "mem_001",
                    "document": None,
                    "reason": "중복",
                }
            ]
        )

        self.assertEqual(result["skipped_count"], 1)
        self.assertEqual(len(collection.insert_calls), 0)

    async def test_find_existing_memories_matches_normalized_fact_when_keywords_differ(self):
        collection = FakeCollection(
            documents=[
                {
                    "memory_id": "mem_010",
                    "user_id": "user_123",
                    "category": "preference",
                    "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                    "keywords": ["맵다"],
                    "status": "active",
                }
            ]
        )
        repository = MongoLTMRepository(collection)

        result = await repository.find_existing_memories(
            user_id="user_123",
            memory_candidates=[
                {
                    "category": "preference",
                    "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
                    "keywords": ["음식 취향"],
                }
            ],
        )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["memory_id"], "mem_010")


if __name__ == "__main__":
    unittest.main()
