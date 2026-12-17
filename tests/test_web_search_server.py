"""Public-search API contract using synthetic auth, database and HTTP only."""
import asyncio
import copy
from contextlib import contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import web_search as web


QUERY = "Raspberry Pi 5 출시일"
RESULT = {"ok": True, "answer": "공개 자료의 모의 요약.",
          "sources": [{"title": "공식 자료", "url": "https://example.org/public"}]}
PROVIDER = {"status": "completed", "output": [
    {"type": "web_search_call", "status": "completed", "action": {"type": "search"}},
    {"type": "message", "role": "assistant", "status": "completed", "content": [
        {"type": "output_text", "text": RESULT["answer"], "annotations": [
            {"type": "url_citation", **RESULT["sources"][0], "start_index": 0, "end_index": 11}]}]}]}
REAL_ASYNC_CLIENT = httpx.AsyncClient


def fake_app():
    database = Mock()
    database.execute.return_value.fetchone.return_value = {"user_name": "가상사용자"}
    scope = Mock(return_value=None)
    @contextmanager
    def connection():
        yield database
    async def authenticate(user_id: str, x_api_key: str | None = Header(default=None)):
        if not x_api_key:
            raise HTTPException(401, "unauthorized")
        if x_api_key != "fixture-key-" + user_id:
            raise HTTPException(403, "forbidden")
    app = FastAPI()
    app.include_router(web.create_router(connection, authenticate, scope))
    return app, database, scope


class WebSearchServerTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-provider-key",
                           "MINDMATE_WEB_SEARCH_ENABLED": "true", "MINDMATE_WEB_SEARCH_MODEL": "synthetic-model"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.app, self.database, self.scope = fake_app()
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.http = AsyncMock()
        self.http.post.return_value = Mock(json=lambda: copy.deepcopy(PROVIDER))
        self.transport = patch.object(web.httpx, "AsyncClient")
        self.factory = self.transport.start()
        self.factory.return_value.__aenter__.return_value = self.http
        self.addCleanup(self.transport.stop)

    def post(self, payload=None, user="fixture", **kwargs):
        return self.client.post(f"/users/{user}/web-search", json={"query": QUERY} if payload is None else payload,
                                headers={"X-API-Key": "fixture-key-" + user}, **kwargs)

    def test_authentication_precedes_database_and_provider(self):
        for headers, status in [({}, 401), ({"X-API-Key": "fixture-key-other"}, 403)]:
            result = self.client.post("/users/fixture/web-search", json={"query": QUERY}, headers=headers)
            self.assertEqual(result.status_code, status)
        self.database.execute.assert_not_called()
        self.factory.assert_not_called()

    def test_voice_tool_to_authenticated_route_and_back(self):
        from src import tools

        def transport(request, timeout):
            self.assertEqual(timeout, 14)
            response = self.client.post(request.full_url, content=request.data, headers=dict(request.header_items()))
            self.assertEqual(response.status_code, 200)
            return io.BytesIO(response.content)

        with patch.multiple(tools, _MEMORY_SERVER_URL="http://testserver", _MEMORY_USER_ID="fixture",
                            _MEMORY_API_KEY="fixture-key-fixture"), patch.object(tools, "build_opener") as opener:
            opener.return_value.open.side_effect = transport
            session = tools.WebSearchSession()
            self.assertEqual(session.execute("search_web", {"query": QUERY}), RESULT)
            self.assertEqual(session.execute("search_web", {"query": QUERY}), RESULT)
        self.http.post.assert_awaited_once()
        self.assertEqual(self.http.post.call_args.kwargs["json"]["input"], QUERY)

    def test_only_public_query_reaches_provider_and_response_is_not_cached(self):
        with redirect_stdout(io.StringIO()) as log:
            response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), RESULT)
        self.assertEqual(response.headers["Cache-Control"], "no-store, private")
        self.factory.assert_called_once_with(timeout=11, follow_redirects=False)
        args, kwargs = self.http.post.call_args
        self.assertEqual(args, ("https://api.openai.com/v1/responses",))
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer synthetic-provider-key"})
        payload = kwargs["json"]
        self.assertEqual(payload["input"], QUERY)
        self.assertFalse(payload["store"])
        self.assertEqual(payload["tool_choice"], "required")
        self.assertEqual(payload["max_tool_calls"], 1)
        self.assertEqual(payload["tools"], [{"type": "web_search", "search_context_size": "low", "external_web_access": True}])
        self.assertEqual(set(payload), {"model", "store", "instructions", "input", "tools", "tool_choice", "max_tool_calls", "max_output_tokens"})
        self.assertNotIn("가상사용자", json.dumps(payload, ensure_ascii=False))
        self.assertNotIn("fixture", json.dumps(payload))
        self.assertEqual(log.getvalue(), "")

    def test_private_malformed_and_oversized_input_never_calls_provider(self):
        values = [None, 123, "x", "공개\n검색", "공개\t검색", "내 전화번호", "test@example.org",
                  "010-1234-5678", "https://private.invalid", "서울시 가상로 12", "a" * 161]
        for value in values:
            with self.subTest(value=value):
                result = self.post({"query": value})
                self.assertEqual(result.json()["code"], "privacy_rejected")
        for body in [{"query": QUERY, "history": "private"}, [], "private", {"query": "x" * 3000}]:
            self.assertEqual(self.post(body).json()["code"], "privacy_rejected")
        result = self.client.post("/users/fixture/web-search", content=b"invalid-json",
                                 headers={"X-API-Key": "fixture-key-fixture", "Content-Type": "application/json"})
        self.assertEqual(result.json()["code"], "privacy_rejected")
        self.factory.assert_not_called()
        self.database.execute.assert_not_called()

    def test_live_document_scope_and_missing_account_are_rejected(self):
        self.scope.return_value = {"use_memory": False}
        self.assertEqual(self.post().status_code, 403)
        self.database.execute.assert_not_called()
        self.scope.return_value = None
        self.database.execute.return_value.fetchone.return_value = None
        self.assertEqual(self.post().json()["code"], "forbidden")
        self.factory.assert_not_called()

    def test_user_name_or_account_identifier_cannot_be_searched(self):
        for query in ["가상 사용자 학교", "FIXTURE 정보"]:
            self.assertEqual(self.post({"query": query}).json()["code"], "privacy_rejected")
        self.factory.assert_not_called()

    def test_mixed_document_scope_is_allowed(self):
        self.scope.return_value = {"use_memory": True}
        self.assertTrue(self.post().json()["ok"])

    def test_blank_key_and_disabled_switch_fail_before_database(self):
        for setting in [{"OPENAI_API_KEY": "  "}, {"MINDMATE_WEB_SEARCH_ENABLED": "false"}]:
            with patch.dict(os.environ, setting):
                self.assertEqual(self.post().json()["code"], "not_configured")
        self.database.execute.assert_not_called()
        self.factory.assert_not_called()

    def test_incomplete_search_or_missing_citations_cannot_be_success(self):
        missing_call = copy.deepcopy(PROVIDER)
        missing_call["output"].pop(0)
        unfinished_call = copy.deepcopy(PROVIDER)
        unfinished_call["output"][0]["status"] = "in_progress"
        no_citation = copy.deepcopy(PROVIDER)
        no_citation["output"][1]["content"][0]["annotations"] = []
        incomplete_message = copy.deepcopy(PROVIDER)
        incomplete_message["output"][1]["status"] = "incomplete"
        for data in [[], {**PROVIDER, "status": "incomplete"}, missing_call, unfinished_call, no_citation, incomplete_message]:
            with self.subTest(data=data):
                # The response mock starts with a callable json; replace it explicitly.
                self.http.post.return_value.json = Mock(return_value=data)
                response = self.post()
                self.assertEqual(response.status_code, 502)
                self.assertFalse(response.json()["ok"])

    def test_invalid_citations_and_malformed_provider_data_fail_closed(self):
        for url in ["javascript:alert(1)", "https://u:p@example.org/", "https://example.org/\n", "https://example.org/a b"]:
            data = copy.deepcopy(PROVIDER)
            data["output"][1]["content"][0]["annotations"][0]["url"] = url
            self.assertIsNone(web._extract(data))
        for content in [[None], [{"type": "output_text", "text": "answer", "annotations": [None]}]]:
            data = copy.deepcopy(PROVIDER)
            data["output"][1]["content"] = content
            self.http.post.return_value.json = Mock(return_value=data)
            self.assertEqual(self.post().json()["code"], "search_failed")

    def test_refusal_or_in_progress_message_is_not_grounded_success(self):
        refused = copy.deepcopy(PROVIDER)
        refused["output"][1]["content"].append({"type": "refusal", "refusal": "synthetic refusal"})
        self.assertIsNone(web._extract(refused))
        unfinished = copy.deepcopy(PROVIDER)
        unfinished["output"][1]["status"] = "in_progress"
        self.assertIsNone(web._extract(unfinished))

    def test_provider_errors_and_timeout_do_not_expose_details(self):
        for error, code, status in [(httpx.ReadTimeout("sensitive-query"), "timeout", 504),
                                    (httpx.ConnectError("sensitive-query"), "search_failed", 502),
                                    (httpx.HTTPStatusError("sensitive-query", request=httpx.Request("POST", "https://example.org"),
                                                          response=httpx.Response(401)), "search_failed", 502),
                                    (ValueError("sensitive-query"), "search_failed", 502)]:
            self.http.post.side_effect = error
            with redirect_stdout(io.StringIO()) as log:
                response = self.post()
            self.assertEqual((response.status_code, response.json()["code"]), (status, code))
            self.assertNotIn("sensitive-query", response.text + log.getvalue())


class WebSearchConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.environment = patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-key", "MINDMATE_WEB_SEARCH_ENABLED": "true"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.app, _, _ = fake_app()
        # ASGI transport dispatches in-process: it cannot open a network socket.
        self.client = REAL_ASYNC_CLIENT(transport=httpx.ASGITransport(app=self.app), base_url="http://fixture")
        self.addAsyncCleanup(self.client.aclose)

    async def post(self, user="fixture"):
        return await self.client.post(f"/users/{user}/web-search", json={"query": QUERY},
                                      headers={"X-API-Key": "fixture-key-" + user})

    async def test_same_account_concurrency_and_cancellation_release_slot_but_consume_quota(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def lookup(*args):
            started.set()
            await release.wait()
            return copy.deepcopy(RESULT)
        with patch.object(web, "_lookup", AsyncMock(side_effect=lookup)) as provider:
            first = asyncio.create_task(self.post())
            await asyncio.wait_for(started.wait(), 2)
            self.assertEqual((await self.post()).status_code, 429)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            release.set()
            for _ in range(5):
                self.assertEqual((await self.post()).status_code, 200)
            self.assertEqual((await self.post()).status_code, 429)
            self.assertEqual(provider.await_count, 6)

    async def test_four_global_slots_and_request_deadline(self):
        started, release = asyncio.Event(), asyncio.Event()
        calls = 0
        async def lookup(*args):
            nonlocal calls
            calls += 1
            if calls == 4:
                started.set()
            await release.wait()
            return copy.deepcopy(RESULT)
        with patch.object(web, "_lookup", AsyncMock(side_effect=lookup)):
            pending = [asyncio.create_task(self.post(f"u{n}")) for n in range(4)]
            try:
                await asyncio.wait_for(started.wait(), 2)
                self.assertEqual((await self.post("u4")).status_code, 429)
            finally:
                release.set()
                self.assertTrue(all(r.status_code == 200 for r in await asyncio.gather(*pending)))
        original_wait_for = asyncio.wait_for
        async def short_deadline(awaitable, timeout):
            self.assertEqual(timeout, 12)
            return await original_wait_for(awaitable, timeout=.01)
        async def blocked(*args):
            await asyncio.Event().wait()
        with patch.object(web, "_lookup", side_effect=blocked), patch.object(web.asyncio, "wait_for", side_effect=short_deadline):
            result = await self.post("deadline")
            self.assertEqual((result.status_code, result.json()["code"]), (504, "timeout"))

    def test_hourly_quota_and_expiry_do_not_store_queries(self):
        budget = web._SearchBudget()
        with patch.object(web.time, "monotonic", return_value=5000) as clock:
            for index in range(30):
                clock.return_value = 5000 + index * 61
                self.assertTrue(budget.acquire("fixture"))
                budget.busy.discard("fixture")
            self.assertFalse(budget.acquire("fixture"))
            clock.return_value = 11000
            self.assertTrue(budget.acquire("fixture"))
            self.assertEqual(list(budget.calls), [(11000, "fixture")])
            global_budget = web._SearchBudget()
            for index in range(120):
                user = f"synthetic-{index}"
                self.assertTrue(global_budget.acquire(user))
                global_budget.busy.discard(user)
            self.assertFalse(global_budget.acquire("synthetic-next"))


if __name__ == "__main__":
    unittest.main()
