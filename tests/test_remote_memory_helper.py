"""원격 메모리 헬퍼의 엔드포인트 조립을 검증하는 테스트."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from mindmate.db import remote_memory_helper as helper


class RemoteMemoryHelperTest(unittest.TestCase):
    """네트워크 없이 메모리 헬퍼의 핵심 흐름을 확인한다."""

    def setUp(self) -> None:
        self._original_api_key = helper.MEMORY_API_KEY
        helper.MEMORY_API_KEY = "test-api-key"

    def tearDown(self) -> None:
        helper.MEMORY_API_KEY = self._original_api_key

    def test_create_session_uses_sessions_endpoint(self) -> None:
        """원본 세션 저장은 `/sessions` 엔드포인트로 전송되어야 한다."""

        calls: list[tuple[str, str, dict | None, dict | None]] = []

        def fake_request(method, path, payload=None, query=None):
            calls.append((method, path, payload, query))
            if method == "GET" and path == "/users/user-1":
                return {"user_id": "user-1", "user_name": "테스트"}
            if method == "POST" and path == "/users/user-1/sessions":
                return {
                    "session_id": "session-1",
                    "user_id": "user-1",
                    "session_date": payload["session_date"],
                    "transcript": payload["turns"],
                    "raw_text": "user: 안녕",
                }
            self.fail(f"예상하지 못한 요청: {method} {path}")

        with patch.object(helper, "_request_json", side_effect=fake_request):
            result = helper.create_session(
                user_id="user-1",
                session_date="2026-05-31",
                turns=[{"role": "user", "text": "안녕"}],
            )

        self.assertEqual(result["session_id"], "session-1")
        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(calls[1][1], "/users/user-1/sessions")
        self.assertEqual(calls[1][2]["turns"], [{"role": "user", "text": "안녕"}])

    def test_save_transcript_and_extract_calls_extract_endpoint(self) -> None:
        """세션 저장 뒤에는 해당 세션의 `/extract` 엔드포인트를 호출해야 한다."""

        paths: list[str] = []

        def fake_request(method, path, payload=None, query=None):
            paths.append(path)
            if method == "GET" and path == "/users/user-1":
                return {"user_id": "user-1", "user_name": "테스트"}
            if method == "POST" and path == "/users/user-1/sessions":
                return {
                    "session_id": "session-1",
                    "user_id": "user-1",
                    "session_date": payload["session_date"],
                    "transcript": payload["turns"],
                    "raw_text": "user: 오늘 공부했어",
                }
            if method == "POST" and path == "/users/user-1/sessions/session-1/extract":
                return {"decisions": [], "counts": {"ADD": 0}}
            self.fail(f"예상하지 못한 요청: {method} {path}")

        with patch.object(helper, "_request_json", side_effect=fake_request):
            result = helper.save_transcript_and_extract(
                user_id="user-1",
                transcript="USER: 오늘 공부했어",
                session_date="2026-05-31",
            )

        self.assertEqual(result["session"]["session_id"], "session-1")
        self.assertIn("/users/user-1/sessions/session-1/extract", paths)
        removed_paths = [
            "/users/user-1/" + "organize" + "-now",
            "/users/user-1/" + "ingest" + "-text",
        ]
        for removed_path in removed_paths:
            self.assertNotIn(removed_path, paths)

    def test_list_memory_facts_filters_type_locally(self) -> None:
        """서버가 돌려준 기억 목록은 필요한 유형만 안전하게 걸러낼 수 있어야 한다."""

        def fake_request(method, path, payload=None, query=None):
            if method == "GET" and path == "/users/user-1":
                return {"user_id": "user-1", "user_name": "테스트"}
            if method == "GET" and path == "/users/user-1/facts":
                return [
                    {"memory_id": 1, "content": "과제하기", "memory_type": "task"},
                    {"memory_id": 2, "content": "커피를 좋아함", "memory_type": "preference"},
                ]
            self.fail(f"예상하지 못한 요청: {method} {path}")

        with patch.object(helper, "_request_json", side_effect=fake_request):
            result = helper.list_memory_facts("user-1", memory_type="task")

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["memory_id"], 1)


if __name__ == "__main__":
    unittest.main()
