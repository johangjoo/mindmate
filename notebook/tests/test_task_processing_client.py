"""T111 client receipts; isolated HTTP mocks, no service or model calls."""
import asyncio
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import UUID

from src.memory_server_client import (
    MemoryProcessingError, MemoryServerClient, MemoryServerHTTPError,
    validate_task_processing,
)

SID = str(UUID(int=1))
COUNTS = dict(created=1, updated=0, cancelled=0, completed=0, duplicates=0, stale=0)


def receipt(session_id=SID):
    return dict(status="done", remaining=0, counts=dict(COUNTS), processed=[
        dict(status="done", processed=True, session_id=session_id, result=dict(COUNTS)),
    ])


class ProcessingClientTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.client = MemoryServerClient("https://example.invalid", "account /?#", "fake-key",
                                         outbox_directory=directory.name)

    def test_partial_failure_preserves_raw_ack_and_matching_task_receipt(self):
        calls = []
        session_id = None
        def post(url, payload, **kwargs):
            nonlocal session_id
            calls.append(url)
            if url.endswith("/sessions"):
                session_id = payload["client_session_id"]
                return dict(session_id=session_id, memory_queue={"enqueued": True})
            raise MemoryServerHTTPError(502, {
                "code": "memory_or_task_processing_failed", "task_processing": receipt(session_id),
            })
        with patch.object(MemoryServerClient, "_post_json", side_effect=post):
            with self.assertRaises(MemoryProcessingError) as caught:
                asyncio.run(self.client.save_session("test", extract=True))
        error = caught.exception
        self.assertTrue(error.raw_saved)
        self.assertEqual(error.session_id, session_id)
        self.assertEqual(error.status_code, 502)
        self.assertEqual(error.task_processing["processed"][0]["session_id"], session_id)
        self.assertEqual(len(calls), 2)
        self.assertEqual(list(self.directory.rglob("*.json")), [])
        with patch.object(MemoryServerClient, "_post_json") as post, \
             patch.object(MemoryServerClient, "_get_json", return_value={"text": "pending"}):
            asyncio.run(self.client.get_memory_pack())
        post.assert_not_called()

    def test_timeout_after_ack_is_unknown_and_never_retries(self):
        def post(url, payload, **kwargs):
            if url.endswith("/sessions"):
                return dict(session_id=payload["client_session_id"], memory_queue={"enqueued": True})
            raise TimeoutError("test timeout")
        with patch.object(MemoryServerClient, "_post_json", side_effect=post) as mock:
            with self.assertRaises(MemoryProcessingError) as caught:
                asyncio.run(self.client.save_session("test", extract=True))
        self.assertTrue(caught.exception.raw_saved)
        self.assertIsNone(caught.exception.task_processing)
        self.assertIsNone(caught.exception.status_code)
        self.assertEqual(mock.call_count, 2)

    def test_raw_upload_failure_does_not_claim_ack(self):
        with patch.object(MemoryServerClient, "_post_json", side_effect=MemoryServerHTTPError(503)):
            with self.assertRaises(MemoryServerHTTPError):
                asyncio.run(self.client.save_session("test", extract=True))
        self.assertEqual(len(list(self.directory.rglob("*.json"))), 1)

    def test_getters_are_read_only_and_account_session_scoped(self):
        with patch.object(MemoryServerClient, "_get_json", return_value={}) as get, \
             patch.object(MemoryServerClient, "_post_json") as post, \
             patch.object(MemoryServerClient, "_recover_uploads") as recover:
            asyncio.run(self.client.get_pending_status())
            asyncio.run(self.client.get_task_processing_status())
            asyncio.run(self.client.get_task_processing_status(SID))
        base = "https://example.invalid/users/account%20%2F%3F%23"
        self.assertEqual([call.args[0] for call in get.call_args_list], [
            base + "/memory-pending/status", base + "/task-processing/status",
            base + "/task-processing/status?session_id=" + SID,
        ])
        post.assert_not_called()
        recover.assert_not_called()

    def test_getter_rejects_invalid_session_id_before_network(self):
        with patch.object(MemoryServerClient, "_get_json") as get:
            with self.assertRaises(ValueError):
                asyncio.run(self.client.get_task_processing_status("other?user=someone"))
        get.assert_not_called()

    def test_http_details_preserve_partial_success_for_get_and_post(self):
        detail = {"code": "task_processing_pending", "task_processing": receipt()}
        for method in ("get", "post"):
            error = HTTPError("https://example.invalid", 409, "error", {},
                              BytesIO(json.dumps({"detail": detail}).encode()))
            with self.subTest(method=method), patch("src.memory_server_client.urlopen", side_effect=error):
                with self.assertRaises(MemoryServerHTTPError) as caught:
                    if method == "get":
                        self.client._get_json("https://example.invalid")
                    else:
                        self.client._post_json("https://example.invalid", {})
            self.assertEqual(caught.exception.status_code, 409)
            self.assertEqual(caught.exception.detail, detail)

    def test_malformed_http_details_still_raise_typed_http_error(self):
        for body in (b"not-json", b"[]", b'{"detail": []}', b'{"detail":{"code":[]}}'):
            error = HTTPError("https://example.invalid", 502, "error", {}, BytesIO(body))
            with self.subTest(body=body), patch("src.memory_server_client.urlopen", side_effect=error):
                with self.assertRaises(MemoryServerHTTPError):
                    self.client._get_json("https://example.invalid")

    def test_receipt_validator_keeps_identity_and_rejects_malformed_success(self):
        valid = receipt()
        self.assertEqual(validate_task_processing(valid), valid)
        self.assertIsNot(validate_task_processing(valid), valid)
        wrong = []
        for key, value in [("status", []), ("remaining", True), ("remaining", 1), ("processed", 1)]:
            item = deepcopy(valid)
            item[key] = value
            wrong.append(item)
        for key, value in [("session_id", "broken"), ("processed", False), ("result", {}), ("status", "busy")]:
            item = deepcopy(valid)
            item["processed"][0][key] = value
            wrong.append(item)
        for key, value in [("created", True), ("updated", -1), ("completed", 1.5)]:
            item = deepcopy(valid)
            item["processed"][0]["result"][key] = value
            wrong.append(item)
        wrong.append({**deepcopy(valid), "counts": {**COUNTS, "created": 999}})
        wrong.append({**deepcopy(valid), "processed": valid["processed"] * 2})
        for item in [None, [], {}, *wrong]:
            with self.subTest(item=item):
                self.assertIsNone(validate_task_processing(item))
                self.assertIsNone(MemoryProcessingError(SID, MemoryServerHTTPError(
                    502, {"task_processing": item})).task_processing)

    def test_busy_receipt_can_preserve_completed_other_sessions_without_claiming_current(self):
        value = {**receipt(), "status": "busy", "remaining": 1}
        error = MemoryProcessingError(str(UUID(int=2)), MemoryServerHTTPError(409, {"task_processing": value}))
        self.assertEqual(error.task_processing["status"], "busy")
        self.assertNotEqual(error.session_id, error.task_processing["processed"][0]["session_id"])

    def test_legacy_uuid_keys_keep_exact_spelling_in_get_and_receipt(self):
        legacy = "abcdef0123456789abcdef0123456789"
        canonical = str(UUID(legacy))
        identifiers = (legacy, canonical, legacy.upper())
        with patch.object(MemoryServerClient, "_get_json", return_value={}) as get:
            for session_id in identifiers:
                asyncio.run(self.client.get_task_processing_status(session_id))
        prefix = "https://example.invalid/users/account%20%2F%3F%23/task-processing/status?session_id="
        self.assertEqual([call.args[0] for call in get.call_args_list],
                         [prefix + session_id for session_id in identifiers])
        value = dict(status="done", remaining=0,
            processed=[receipt(session_id)["processed"][0] for session_id in identifiers],
            counts={key: number * len(identifiers) for key, number in COUNTS.items()})
        validated = validate_task_processing(value)
        self.assertEqual([row["session_id"] for row in validated["processed"]], list(identifiers))
        error = MemoryProcessingError(legacy, MemoryServerHTTPError(502, {
            "task_processing": receipt(canonical),
        }))
        self.assertEqual(error.session_id, legacy)
        self.assertEqual(error.task_processing["processed"][0]["session_id"], canonical)
        self.assertNotEqual(error.session_id, error.task_processing["processed"][0]["session_id"])


if __name__ == "__main__":
    unittest.main()
