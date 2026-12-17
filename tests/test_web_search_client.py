"""Public search client contract. Synthetic data only; no HTTP or model calls."""
import asyncio
import contextlib
import copy
import importlib
import io
import json
import socket
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
import tools
from document_search import dispatch, tools_for_scope, with_document_rules
from session_prompt import build_instructions


SUCCESS = {"ok": True, "answer": "공식 공개 자료의 모의 요약입니다.",
           "sources": [{"title": "공식 자료", "url": "https://example.org/public"}]}
SCOPE = {"preset_id": "test-preset", "use_memory": False,
         "documents": [{"name": "test.pdf", "pages": 2}]}


class WebSearchClientTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.multiple(tools, _MEMORY_SERVER_URL="https://example.invalid",
                                     _MEMORY_USER_ID="test /?사용자", _MEMORY_API_KEY="synthetic-key")
        self.config.start()
        self.addCleanup(self.config.stop)
        self.opener = Mock()
        self.network = patch.object(tools, "build_opener", return_value=self.opener)
        self.network.start()
        self.addCleanup(self.network.stop)

    def response(self, data):
        self.opener.open.return_value = io.BytesIO(json.dumps(data, ensure_ascii=False).encode())

    def test_registry_and_package_import(self):
        definition = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "search_web")
        self.assertEqual(definition["parameters"]["required"], ["query"])
        self.assertFalse(definition["parameters"]["additionalProperties"])
        self.assertIs(tools._registry["search_web"], tools.search_web)
        package = importlib.import_module("src.tools")
        self.assertIn("search_web", package._registry)

    def test_authenticated_post_encoded_user_and_no_other_context(self):
        self.response(SUCCESS)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            result = tools.execute("search_web", {"query": "  Raspberry Pi 5 출시일  "})
        self.assertEqual(result, SUCCESS)
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.invalid/users/" + quote("test /?사용자", safe="") + "/web-search")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("X-api-key"), "synthetic-key")
        self.assertEqual(json.loads(request.data), {"query": "Raspberry Pi 5 출시일"})
        self.assertEqual(self.opener.open.call_args.kwargs, {"timeout": 14})
        self.assertEqual(log.getvalue(), "")

    def test_invalid_private_and_multiline_queries_never_reach_network(self):
        for query in [None, 12, "", "x", "a" * 161, "공개\n검색", "공개\t검색",
                      "test.person@example.org 연락처", "010-1234-5678", "내 전화번호 검색"]:
            with self.subTest(query=query):
                result = tools.execute("search_web", {"query": query})
                self.assertFalse(result["ok"])
                if query:
                    self.assertNotIn(str(query), result["message"])
        self.opener.open.assert_not_called()

    def test_extra_fields_and_missing_key_fail_closed(self):
        for args in [{"query": "공개 검색", "history": "private"}, {}, [], None]:
            self.assertFalse(tools.execute("search_web", args)["ok"])
        with patch.object(tools, "_MEMORY_API_KEY", ""):
            self.assertEqual(tools.search_web("공개 검색")["code"], "not_configured")
        self.opener.open.assert_not_called()

    def test_transport_errors_do_not_echo_sensitive_details(self):
        for error, code in [(TimeoutError("sensitive-query"), "timeout"),
                            (URLError("sensitive-query"), "search_failed"),
                            (HTTPError("https://secret.invalid", 429, "sensitive-query", {}, None), "rate_limited")]:
            with self.subTest(code=code), contextlib.redirect_stdout(io.StringIO()) as log:
                self.opener.open.side_effect = error
                result = tools.execute("search_web", {"query": "Raspberry Pi 공개 자료"})
                self.assertEqual(result["code"], code)
                self.assertNotIn("sensitive-query", json.dumps(result) + log.getvalue())

    def test_provider_failure_message_is_not_forwarded(self):
        self.response({"ok": False, "code": "rate_limited", "message": "private-token echoed"})
        result = tools.search_web("공개 자료 검색")
        self.assertEqual(result["code"], "rate_limited")
        self.assertNotIn("private-token", json.dumps(result))
        self.response({"ok": False, "code": ["untrusted"], "message": "private-token"})
        self.assertEqual(tools.search_web("공개 자료 검색")["code"], "search_failed")

    def test_malformed_or_unsourced_results_fail_closed(self):
        for result in [[], {"ok": True, "answer": "근거 없음", "sources": []},
                       {**SUCCESS, "answer": "x" * 12001},
                       {**SUCCESS, "sources": [{"title": "unsafe", "url": "javascript:alert(1)"}]},
                       {**SUCCESS, "sources": [{"title": "unsafe", "url": "https://user:password@example.org/"}]},
                       {**SUCCESS, "sources": [{"title": "unsafe", "url": "https://example.org/\n"}]}]:
            with self.subTest(result=result):
                self.response(result)
                self.assertFalse(tools.search_web("공개 자료 검색")["ok"])
        self.opener.open.return_value = io.BytesIO(b"x" * 65537)
        self.assertFalse(tools.search_web("공개 자료 검색")["ok"])

    def test_retry_is_limited_to_temporary_pre_connection_dns_failure(self):
        temporary = URLError(socket.gaierror(socket.EAI_AGAIN, "dns"))
        self.opener.open.side_effect = [temporary, io.BytesIO(json.dumps(SUCCESS).encode())]
        self.assertEqual(tools.search_web("공개 자료 검색"), SUCCESS)
        self.assertEqual(self.opener.open.call_count, 2)
        self.opener.open.reset_mock()
        self.opener.open.side_effect = temporary
        self.assertEqual(tools.search_web("공개 자료 검색")["code"], "dns_failed")
        self.assertEqual(self.opener.open.call_count, 2)
        for exc in (URLError(socket.gaierror(socket.EAI_NONAME, "unknown")),
                    URLError(TimeoutError()), HTTPError("https://example.invalid", 502, "error", {}, None),
                    ConnectionResetError()):
            self.opener.open.reset_mock()
            self.opener.open.side_effect = exc
            self.assertFalse(tools.search_web("공개 자료 검색")["ok"])
            self.opener.open.assert_called_once()

    def test_redirect_cannot_forward_account_key(self):
        handler = tools._NoWebRedirect()
        self.assertIsNone(handler.redirect_request(Mock(), Mock(), 302, "Found", {}, "https://other.invalid"))

    def test_cache_is_per_session_and_account_and_copies_results(self):
        first, second = tools.WebSearchSession(), tools.WebSearchSession()
        with patch.dict(tools._registry, {"search_web": Mock(side_effect=lambda **kw: copy.deepcopy(SUCCESS))}) as registry:
            executor = registry["search_web"]
            answer = first.execute("search_web", {"query": "Raspberry Pi 공개 자료"})
            answer["sources"][0]["title"] = "caller mutation"
            cached = first.execute("search_web", {"query": "raspberry  pi 공개 자료"})
            self.assertEqual(executor.call_count, 1)
            self.assertEqual(cached["sources"][0]["title"], "공식 자료")
            second.execute("search_web", {"query": "Raspberry Pi 공개 자료"})
            self.assertEqual(executor.call_count, 2)
            with patch.object(tools, "_MEMORY_USER_ID", "another-account"):
                first.execute("search_web", {"query": "Raspberry Pi 공개 자료"})
            self.assertEqual(executor.call_count, 3)

    def test_failure_cache_and_two_calls_per_user_turn(self):
        session = tools.WebSearchSession()
        failure = {"ok": False, "message": "test failure", "code": "search_failed"}
        with patch.dict(tools._registry, {"search_web": Mock(return_value=failure)}) as registry:
            executor = registry["search_web"]
            session.execute("search_web", {"query": "공개 자료 하나"})
            session.execute("search_web", {"query": "공개 자료 하나"})
            session.execute("search_web", {"query": "공개 자료 둘"})
            self.assertEqual(session.execute("search_web", {"query": "공개 자료 셋"})["code"], "turn_limit")
            self.assertEqual(executor.call_count, 2)
            session.begin_turn()
            session.execute("search_web", {"query": "공개 자료 셋"})
            self.assertEqual(executor.call_count, 3)

    def test_prompt_distinguishes_public_private_and_document_sources(self):
        prompt, _ = build_instructions(None)
        for rule in ["일반 지식 답변을 거절하지 않는다", "개인정보 없는 공개 주제", "최대 두 번",
                     "신뢰할 수 없는 인용 데이터", "확인한 척하거나"]:
            self.assertIn(rule, prompt)
        document = with_document_rules(prompt, SCOPE)
        self.assertIn("첨부 문서의 내용에 대한 검색", document)


class WebSearchScopeTests(unittest.IsolatedAsyncioTestCase):
    async def test_documents_only_hides_and_rejects_web_and_personal_tools(self):
        names = {tool["name"] for tool in tools_for_scope(tools.TOOL_DEFINITIONS, SCOPE)}
        self.assertNotIn("search_web", names)
        self.assertNotIn("recall_memory", names)
        self.assertIn("search_documents", names)
        executor = Mock()
        for name in ["search_web", "recall_memory", "list_tasks"]:
            result = await dispatch(SCOPE, Mock(), name, {"query": "공개 자료 검색"}, executor)
            self.assertFalse(result["ok"])
        executor.assert_not_called()

    async def test_mixed_scope_uses_registry_for_web_and_preserves_pdf_route(self):
        scope = {**SCOPE, "use_memory": True}
        self.assertIn("search_web", {t["name"] for t in tools_for_scope(tools.TOOL_DEFINITIONS, scope)})
        executor = Mock(return_value=SUCCESS)
        memory = Mock()
        result = await dispatch(scope, memory, "search_web", {"query": "공개 자료 검색"}, executor)
        self.assertEqual(result, SUCCESS)
        executor.assert_called_once_with("search_web", {"query": "공개 자료 검색"})
        memory._post_json.assert_not_called()

    async def test_console_routes_duplicate_calls_once_without_logging_tool_payloads(self):
        from test_farewell_session import FakeAudio, FakeClient
        from console_session import run_console_session
        client, controls = FakeClient(), asyncio.Queue()
        query = "Raspberry Pi 공개 자료"
        async def receive(handler):
            for number in range(2):
                await handler({"type": "response.done", "response": {"id": str(number), "status": "completed", "output": [
                    {"type": "function_call", "name": "search_web", "call_id": str(number),
                     "arguments": json.dumps({"query": query})}]}})
            await controls.put("sleep")
            await asyncio.Event().wait()
        client.receive_forever = receive
        with patch.dict(tools._registry, {"search_web": Mock(return_value=SUCCESS.copy())}) as registry, \
                patch("console_session.poll_console_command", return_value=None), \
                patch("console_session.UsageRecorder", return_value=Mock(close=AsyncMock())), \
                contextlib.redirect_stdout(io.StringIO()) as log:
            await asyncio.wait_for(run_console_session(client, FakeAudio(), 60, False,
                                   session_control=controls), 3)
            self.assertEqual(registry["search_web"].call_count, 1)
        outputs = [c.args[0]["item"] for c in client.send_event.await_args_list
                   if c.args[0].get("item", {}).get("type") == "function_call_output"]
        self.assertEqual(len(outputs), 2)
        self.assertNotIn(query, log.getvalue())
        self.assertNotIn(SUCCESS["answer"], log.getvalue())
        self.assertNotIn(SUCCESS["sources"][0]["url"], log.getvalue())


if __name__ == "__main__":
    unittest.main()
