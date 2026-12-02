"""Prompt voice API tests using temporary metadata and a mock HTTP transport."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server import live_voices as voices


def body(**changes):
    return {"request_id": str(uuid4()), "name": "차분한 한국어 음성",
            "prompt": "중간 높이의 차분하고 또렷한 성인 목소리", **changes}


class Provider:
    def __init__(self):
        self.requests = []
        self.post_count = 0
        self.override = None

    async def __call__(self, request):
        self.requests.append(request)
        if self.override is not None:
            result = self.override(request)
            return await result if hasattr(result, "__await__") else result
        if request.method == "POST":
            self.post_count += 1
            return httpx.Response(200, json={"id": f"voice_test{self.post_count}", "type": "prompt",
                "object": "audio.voice", "created_at": 123, "name": "ignored remote name"})
        voice_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"id": voice_id, "object": "audio.voice.deleted", "deleted": True})


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "live-voices"
        self.provider = Provider()
        self.service = voices.LiveVoiceService(self.root, transport=httpx.MockTransport(self.provider))
        self.key = patch.dict("os.environ", {"OPENAI_API_KEY": "synthetic-project-secret"})
        self.key.start()
        self.addCleanup(self.key.stop)
        self.addAsyncCleanup(self.service.shutdown)

    async def settle(self):
        if self.service._jobs:
            await asyncio.gather(*self.service._jobs, return_exceptions=True)

    async def ready(self, request=None, user="alice"):
        request = request or body()
        initial, is_new = await self.service.submit(user, request)
        self.assertTrue(is_new)
        self.assertEqual(initial["status"], "creating")
        await self.settle()
        result = self.service.get_request(user, request["request_id"])
        self.assertEqual(result["status"], "ready")
        return result

    async def test_construction_and_empty_listing_do_not_create_files_or_http(self):
        self.assertFalse(self.root.exists())
        self.assertEqual(self.service.list("alice")["voices"], [])
        self.assertEqual(self.service.list("alice")["requests"], [])
        self.assertFalse(self.root.exists())
        self.assertEqual(self.provider.requests, [])

    async def test_prompt_only_wire_contract_original_prompt_and_no_selection(self):
        request = body()
        result = await self.ready(request)
        sent = self.provider.requests[0]
        self.assertEqual(str(sent.url), voices.VOICE_URL)
        self.assertEqual(sent.headers["authorization"], "Bearer synthetic-project-secret")
        self.assertEqual(json.loads(sent.content), {"type": "prompt", "model": "auto",
                         "name": request["name"], "prompt": request["prompt"]})
        self.assertEqual(self.service.resolve_voice("alice", result["voice_id"]), {
            "voice_id": result["voice_id"], "name": request["name"], "prompt": request["prompt"]})
        self.assertFalse(list(self.root.rglob("selection*")))
        self.assertNotIn("synthetic-project-secret", json.dumps(self.service.list("alice")))

    async def test_repeated_uuid_returns_saved_result_without_creation(self):
        request = body()
        first = await self.ready(request)
        again, is_new = await self.service.submit("alice", request)
        self.assertFalse(is_new)
        self.assertEqual(again, first)
        self.assertEqual(len(self.provider.requests), 1)
        with self.assertRaises(voices.LiveVoiceError) as caught:
            await self.service.submit("alice", {**request, "prompt": "다른 설명"})
        self.assertEqual((caught.exception.status_code, caught.exception.code), (409, "voice_request_id_conflict"))
        self.assertEqual(len(self.provider.requests), 1)

    async def test_prompt_whitespace_is_preserved_in_ack_and_idempotency(self):
        request = body(name="  차분한 목소리  ", prompt="\n 또렷하게 말하는 목소리. \n")
        result = await self.ready(request)
        for field in ("name", "prompt"):
            self.assertEqual(result[field], request[field])
            self.assertEqual(json.loads(self.provider.requests[0].content)[field], request[field])
        again, is_new = await self.service.submit("alice", request)
        self.assertFalse(is_new)
        self.assertEqual(again, result)
        with self.assertRaises(voices.LiveVoiceError) as caught:
            await self.service.submit("alice", {**request, "prompt": request["prompt"].strip()})
        self.assertEqual(caught.exception.code, "voice_request_id_conflict")
        self.assertEqual(len(self.provider.requests), 1)

    async def test_delete_returns_full_record_on_first_and_repeated_request(self):
        ready = await self.ready()
        deleted = await self.service.delete("alice", ready["voice_id"])
        saved = self.service.get_request("alice", ready["request_id"])
        self.assertEqual(deleted, {**saved, "deleted": True})
        self.assertEqual(saved["status"], "deleted")
        for field in ("request_id", "voice_id", "name", "prompt", "created_at"):
            self.assertEqual(deleted[field], ready[field])
        self.assertEqual(await self.service.delete("alice", ready["voice_id"]), deleted)
        self.assertEqual(len(self.provider.requests), 2)

    async def test_invalid_fields_and_unicode_never_send_or_reserve(self):
        invalid = [body(model="other"), body(type="audio_sample"), body(audio_sample="file"),
                   body(prompt=" "), body(name="x" * 257), body(prompt="x" * 2001),
                   body(request_id="../escape"), body(name="bad\ud800"), body(prompt="bad\udfff")]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(voices.LiveVoiceError) as caught:
                await self.service.submit("alice", request)
            self.assertEqual(caught.exception.status_code, 422)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.provider.requests, [])

    async def test_another_owner_cannot_list_resolve_or_delete_voice(self):
        result = await self.ready()
        self.assertEqual(self.service.list("bob")["voices"], [])
        for action in [lambda: self.service.resolve_voice("bob", result["voice_id"]),
                       lambda: self.service.get_request("bob", result["request_id"])]:
            with self.assertRaises(voices.LiveVoiceError) as caught:
                action()
            self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(voices.LiveVoiceError) as caught:
            await self.service.delete("bob", result["voice_id"])
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(len(self.provider.requests), 1)

    async def test_unknown_create_is_durable_and_never_retried(self):
        def timeout(request):
            raise httpx.ReadTimeout("sensitive provider diagnostic synthetic-project-secret")
        self.provider.override = timeout
        request = body()
        await self.service.submit("alice", request)
        await self.settle()
        state = self.service.get_request("alice", request["request_id"])
        self.assertEqual(state["status"], "outcome_unknown")
        self.assertNotIn("sensitive", json.dumps(state))
        self.assertNotIn("synthetic-project-secret", json.dumps(state))
        self.assertEqual((await self.service.submit("alice", request))[0], state)
        other = voices.LiveVoiceService(self.root, transport=httpx.MockTransport(self.provider))
        replay, is_new = await other.submit("alice", request)
        await other.shutdown()
        self.assertFalse(is_new)
        self.assertEqual(replay["status"], "outcome_unknown")
        self.assertEqual(len(self.provider.requests), 1)

    async def test_provider_408_is_unknown_while_explicit_rejection_is_failed(self):
        for code, expected in [(408, "outcome_unknown"), (500, "outcome_unknown"), (422, "failed"), (429, "failed")]:
            with self.subTest(code=code):
                self.provider.override = lambda request, status=code: httpx.Response(status, json={"error": {"message": "private"}})
                request = body()
                await self.service.submit("alice", request)
                await self.settle()
                result = self.service.get_request("alice", request["request_id"])
                self.assertEqual(result["status"], expected)
                self.assertNotIn("private", json.dumps(result))

    async def test_redirect_and_invalid_success_are_never_followed_or_ready(self):
        replies = [httpx.Response(302, headers={"location": "https://example.invalid"}),
                   httpx.Response(200, json={"id": "../voice_wrong", "type": "prompt", "object": "audio.voice"}),
                   httpx.Response(200, json={"id": "voice_other", "type": "audio_sample", "object": "audio.voice"})]
        for response in replies:
            self.provider.override = lambda request, result=response: result
            request = body()
            await self.service.submit("alice", request)
            await self.settle()
            self.assertEqual(self.service.get_request("alice", request["request_id"])["status"], "outcome_unknown")
        self.assertEqual(len(self.provider.requests), 3)

    async def test_missing_configuration_does_not_leave_reserved_slot(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            with self.assertRaises(voices.LiveVoiceError) as caught:
                await self.service.submit("alice", body())
        self.assertEqual(caught.exception.code, "live_voice_not_configured")
        self.assertEqual(self.service.list("alice")["requests"], [])
        self.assertEqual(self.provider.requests, [])

    async def test_pending_one_and_same_uuid_across_service_instances(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(request):
            entered.set()
            await release.wait()
            return httpx.Response(200, json={"id": "voice_slow", "type": "prompt", "object": "audio.voice"})
        self.provider.override = slow
        request = body()
        await self.service.submit("alice", request)
        await entered.wait()
        second = voices.LiveVoiceService(self.root, transport=httpx.MockTransport(self.provider))
        self.addAsyncCleanup(second.shutdown)
        self.assertEqual(second.get_request("alice", request["request_id"])["status"], "creating")
        repeated, is_new = await second.submit("alice", request)
        self.assertFalse(is_new)
        self.assertEqual(repeated["status"], "creating")
        with self.assertRaises(voices.LiveVoiceError) as caught:
            await second.submit("alice", body())
        self.assertEqual(caught.exception.code, "voice_creation_in_progress")
        self.assertEqual(len(self.provider.requests), 1)
        release.set()
        await self.settle()
        self.assertEqual(second.get_request("alice", request["request_id"])["status"], "ready")

    async def test_five_slots_include_unknown_and_deletion_releases_one(self):
        self.provider.override = lambda request: httpx.Response(408)
        unknown = body()
        await self.service.submit("alice", unknown)
        await self.settle()
        self.provider.override = None
        ready = [await self.ready() for _ in range(4)]
        with self.assertRaises(voices.LiveVoiceError) as caught:
            await self.service.submit("alice", body())
        self.assertEqual(caught.exception.code, "live_voice_limit_reached")
        self.assertEqual(len(self.provider.requests), 5)
        await self.service.delete("alice", ready[0]["voice_id"])
        await self.ready()
        self.assertEqual(len(self.service.list("alice")["voices"]), 4)

    async def test_successful_delete_keeps_request_tombstone(self):
        request = body()
        result = await self.ready(request)
        deleted = await self.service.delete("alice", result["voice_id"])
        self.assertTrue(deleted["deleted"])
        self.assertEqual(await self.service.delete("alice", result["voice_id"]), deleted)
        repeated, is_new = await self.service.submit("alice", request)
        self.assertFalse(is_new)
        self.assertEqual(repeated["status"], "deleted")
        self.assertEqual(len(self.provider.requests), 2)
        self.assertEqual(self.service.list("alice")["voices"], [])
        with self.assertRaises(voices.LiveVoiceError):
            self.service.resolve_voice("alice", result["voice_id"])

    async def test_failed_delete_never_claims_success_and_can_be_retried(self):
        result = await self.ready()
        for response in [httpx.Response(403), httpx.Response(404),
                         httpx.Response(200, json={"id": "voice_wrong", "deleted": True, "object": "audio.voice.deleted"})]:
            self.provider.override = lambda request, reply=response: reply
            with self.assertRaises(voices.LiveVoiceError):
                await self.service.delete("alice", result["voice_id"])
            listed = self.service.list("alice")["voices"][0]
            self.assertNotEqual(listed["status"], "deleted")
            with self.assertRaises(voices.LiveVoiceError):
                self.service.resolve_voice("alice", result["voice_id"])
        self.provider.override = None
        self.assertTrue((await self.service.delete("alice", result["voice_id"]))["deleted"])

    async def test_shutdown_records_unknown_and_releases_operation_lock(self):
        entered = asyncio.Event()
        async def never_finish(request):
            entered.set()
            await asyncio.Event().wait()
        self.provider.override = never_finish
        request = body()
        await self.service.submit("alice", request)
        await entered.wait()
        with patch.object(voices, "SHUTDOWN_TIMEOUT", 0.01):
            await self.service.shutdown()
        self.assertEqual(self.service.get_request("alice", request["request_id"])["status"], "outcome_unknown")
        self.assertFalse(self.service._jobs)
        with self.assertRaises(voices.LiveVoiceError):
            await self.service.submit("alice", body())
        await self.service.start()
        repeated, is_new = await self.service.submit("alice", request)
        self.assertFalse(is_new)
        self.assertEqual(repeated["status"], "outcome_unknown")
        self.assertEqual(len(self.provider.requests), 1)

    async def test_cancelled_submitter_does_not_cancel_remote_creation(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(request):
            entered.set()
            await release.wait()
            return httpx.Response(200, json={"id": "voice_after_disconnect", "type": "prompt", "object": "audio.voice"})
        self.provider.override = slow
        request = body()
        submitter = asyncio.create_task(self.service.submit("alice", request))
        # Allow submit() to launch its independent job and suspend on shield,
        # then disconnect before its initial response is delivered.
        await asyncio.sleep(0)
        submitter.cancel()
        await asyncio.gather(submitter, return_exceptions=True)
        self.assertTrue(submitter.cancelled())
        await entered.wait()
        release.set()
        await self.settle()
        self.assertEqual(self.service.get_request("alice", request["request_id"])["status"], "ready")
        self.assertEqual(len(self.provider.requests), 1)

    async def test_deleting_record_is_not_mistaken_for_interrupted_job(self):
        result = await self.ready()
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow_delete(request):
            entered.set()
            await release.wait()
            return httpx.Response(200, json={"id": result["voice_id"], "object": "audio.voice.deleted", "deleted": True})
        self.provider.override = slow_delete
        deletion = asyncio.create_task(self.service.delete("alice", result["voice_id"]))
        await entered.wait()
        second = voices.LiveVoiceService(self.root, transport=httpx.MockTransport(self.provider))
        self.assertEqual(second.get_request("alice", result["request_id"])["status"], "deleting")
        with self.assertRaises(voices.LiveVoiceError):
            second.resolve_voice("alice", result["voice_id"])
        release.set()
        self.assertTrue((await deletion)["deleted"])
        self.assertEqual(second.get_request("alice", result["request_id"])["status"], "deleted")
        await second.shutdown()

    async def test_shutdown_during_delete_records_unknown_and_404_does_not_confirm(self):
        result = await self.ready()
        entered = asyncio.Event()
        async def slow_delete(request):
            entered.set()
            await asyncio.Event().wait()
        self.provider.override = slow_delete
        deletion = asyncio.create_task(self.service.delete("alice", result["voice_id"]))
        await entered.wait()
        with patch.object(voices, "SHUTDOWN_TIMEOUT", 0.01):
            await self.service.shutdown()
        await asyncio.gather(deletion, return_exceptions=True)
        self.assertEqual(self.service.get_request("alice", result["request_id"])["status"], "delete_unknown")
        await self.service.start()
        self.provider.override = lambda request: httpx.Response(404)
        with self.assertRaises(voices.LiveVoiceError):
            await self.service.delete("alice", result["voice_id"])
        self.assertEqual(self.service.get_request("alice", result["request_id"])["status"], "delete_failed")
        self.assertEqual(len(self.service.list("alice")["voices"]), 1)

    async def test_provider_total_timeout_finishes_without_retry(self):
        async def never_finish(request):
            await asyncio.Event().wait()
        self.provider.override = never_finish
        request = body()
        with patch.object(voices, "PROVIDER_TIMEOUT", 0.02):
            await self.service.submit("alice", request)
            await self.settle()
        self.assertEqual(self.service.get_request("alice", request["request_id"])["status"], "outcome_unknown")
        self.assertEqual(len(self.provider.requests), 1)

    async def test_crashed_creation_is_recovered_without_remote_post(self):
        request = body()
        await self.ready(request)
        meta = self.service._read("alice", request["request_id"])
        meta.update(status="creating", voice_id=None)
        self.service._write("alice", meta)
        restarted = voices.LiveVoiceService(self.root, transport=httpx.MockTransport(self.provider))
        result = restarted.get_request("alice", request["request_id"])
        self.assertEqual(result["status"], "outcome_unknown")
        self.assertEqual(result["error"], "voice_creation_interrupted")
        self.assertEqual((await restarted.submit("alice", request))[0]["status"], "outcome_unknown")
        await restarted.shutdown()
        self.assertEqual(len(self.provider.requests), 1)

    async def test_storage_failure_after_provider_success_cannot_report_ready(self):
        original = self.service._write
        def fail_final(user, meta):
            if meta["status"] == "ready":
                raise OSError("private disk path")
            return original(user, meta)
        request = body()
        with patch.object(self.service, "_write", side_effect=fail_final):
            initial, _ = await self.service.submit("alice", request)
            self.assertEqual(initial["status"], "creating")
            await self.settle()
        state = self.service.get_request("alice", request["request_id"])
        self.assertEqual(state["status"], "outcome_unknown")
        await self.service.submit("alice", request)
        self.assertEqual(len(self.provider.requests), 1)

    async def test_corrupt_owner_metadata_fails_closed(self):
        request = body()
        result = await self.ready(request)
        meta = self.service._read("alice", request["request_id"])
        meta["owner"] = voices._owner("bob")
        self.service._write("alice", meta)
        with self.assertRaises(voices.LiveVoiceError) as caught:
            self.service.resolve_voice("alice", result["voice_id"])
        self.assertEqual(caught.exception.code, "live_voice_storage_error")
        self.assertEqual(self.service.list("bob")["voices"], [])


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.provider = Provider()
        self.service = voices.LiveVoiceService(Path(self.temp.name) / "voices", transport=httpx.MockTransport(self.provider))
        self.authorize = Mock()
        def authenticate(user_id: str, x_api_key: str | None = Header(default=None)):
            if x_api_key != "key-" + user_id:
                raise HTTPException(401, "unauthorized")
        self.authenticate = authenticate
        self.app = FastAPI()
        self.app.include_router(voices.create_router(authenticate, service=self.service, authorize_create=self.authorize))
        self.key = patch.dict("os.environ", {"OPENAI_API_KEY": "synthetic-project-secret"})
        self.key.start()
        self.addCleanup(self.key.stop)

    def test_create_202_poll_repeat_200_and_local_list(self):
        request = body()
        with TestClient(self.app) as client:
            headers = {"X-API-Key": "key-alice"}
            response = client.post("/users/alice/live/voices", headers=headers, json=request)
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["status"], "creating")
            for _ in range(20):
                state = client.get("/users/alice/live/voices/requests/" + request["request_id"], headers=headers)
                if state.json()["status"] == "ready":
                    break
            self.assertEqual(state.json()["status"], "ready")
            self.assertIn("no-store", state.headers["cache-control"])
            repeated = client.post("/users/alice/live/voices", headers=headers, json=request)
            self.assertEqual(repeated.status_code, 200)
            self.assertEqual(repeated.json()["voice_id"], state.json()["voice_id"])
            listed = client.get("/users/alice/live/voices", headers=headers).json()
            self.assertEqual(len(listed["voices"]), 1)
            self.assertEqual(listed["limits"]["max_voices"], 5)
        self.assertEqual(len(self.provider.requests), 1)

    def test_auth_and_extra_create_permission_precede_reservation(self):
        with TestClient(self.app) as client:
            for method, path in [("get", "/users/alice/live/voices"), ("post", "/users/alice/live/voices"),
                                 ("delete", "/users/alice/live/voices/voice_unknown")]:
                response = getattr(client, method)(path)
                self.assertEqual(response.status_code, 401)
            self.authorize.side_effect = HTTPException(403, "not enabled")
            response = client.post("/users/alice/live/voices", headers={"X-API-Key": "key-alice"}, json=body())
            self.assertEqual(response.status_code, 403)
            self.assertFalse(self.service.root.exists())
            self.assertEqual(client.get("/users/alice/live/voices", headers={"X-API-Key": "key-alice"}).status_code, 200)
        self.assertEqual(self.provider.requests, [])

    def test_false_async_create_authorizer_denies_creation(self):
        async def deny(user_id):
            return False
        app = FastAPI()
        app.include_router(voices.create_router(self.authenticate, service=self.service, authorize_create=deny))
        with TestClient(app) as client:
            response = client.post("/users/alice/live/voices", headers={"X-API-Key": "key-alice"}, json=body())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.service.root.exists())

    def test_invalid_json_duplicate_fields_large_body_and_surrogate_are_rejected(self):
        with TestClient(self.app) as client:
            for content, expected in [(b"{broken", 422), (b'{"name":"a","name":"b"}', 422),
                                      (b"x" * 32769, 413), (json.dumps(body(prompt="\ud800")).encode(), 422)]:
                response = client.post("/users/alice/live/voices", headers={"X-API-Key": "key-alice"}, content=content)
                self.assertEqual(response.status_code, expected)
        self.authorize.assert_not_called()
        self.assertEqual(self.provider.requests, [])


if __name__ == "__main__":
    unittest.main()
