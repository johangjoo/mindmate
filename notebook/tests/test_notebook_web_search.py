"""Offline notebook search contracts. Use synthetic data only."""
import asyncio
import contextlib
import io
import json
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests")]

import tools
import web_search as web
from session_prompt import build_instructions


def configure(user=None):
    tools.set_memory_server_config("https://relay.example/base/", "id/ 한", "synthetic-key",
                                   search_context={"user": user or {}})


def response(**changes):
    result = dict(ok=True, answer="Synthetic evidence",
                  sources=[{"title": "Synthetic source", "url": "https://example.org/a"}])
    result.update(changes)
    return io.BytesIO(json.dumps(result).encode())


def search(query):
    return tools.execute("search_web", {"query": query})


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        configure()
        self.fetch = self.enterContext(patch.object(web, "_open", side_effect=lambda *a, **kw: response()))

    async def test_authenticated_keyword_only_and_no_raw_logs(self):
        self.fetch.side_effect = None
        self.fetch.return_value = response(action="end_session", internal="hidden")
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            result = await asyncio.to_thread(search, "공개   주제")
        self.assertTrue(result["ok"])
        self.assertEqual(set(result), {"ok", "answer", "sources"})
        self.assertEqual(printed.getvalue(), "")
        req = self.fetch.call_args.args[0]
        self.assertEqual(req.full_url, "https://relay.example/base/users/id%2F%20%ED%95%9C/web-search")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(self.fetch.call_args.kwargs, {"timeout": 14})
        self.assertEqual(req.get_header("X-api-key"), "synthetic-key")
        self.assertEqual(req.get_header("User-agent"), "MindmateRaspberryPi/1.0")
        self.assertEqual(req.get_header("Accept"), "application/json")
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(req.data), {"query": "공개 주제"})
        self.assertIsNone(web._NoRedirect().redirect_request(req, None, 307, "", {}, "https://elsewhere.invalid"))

    async def test_only_temporary_dns_retries_once_without_changing_request_or_budget(self):
        self.fetch.side_effect = [URLError(socket.gaierror(socket.EAI_AGAIN, "temporary")), response()]
        self.assertTrue(search("공개 정보")["ok"])
        first, second = self.fetch.call_args_list
        self.assertIs(first.args[0], second.args[0])
        self.assertEqual(first.kwargs, second.kwargs)
        self.assertEqual(second.kwargs, {"timeout": 14})
        self.assertEqual(search("공개 정보")["code"], "duplicate")
        self.fetch.side_effect = [response(), response(), response()]
        for topic in ("주제 하나", "주제 둘", "주제 셋"):
            self.assertTrue(search(topic)["ok"])
        self.assertEqual(search("주제 넷")["code"], "limited")
        self.assertEqual(self.fetch.call_count, 5)

    async def test_second_dns_failure_never_causes_a_third_attempt(self):
        self.fetch.side_effect = [URLError(socket.gaierror(socket.EAI_AGAIN, "hidden")),
                                  URLError(socket.gaierror(socket.EAI_AGAIN, "hidden")), response()]
        result = search("공개 정보")
        self.assertEqual(result["code"], "unavailable")
        self.assertNotIn("hidden", str(result))
        self.assertEqual(self.fetch.call_count, 2)

    async def test_no_retry_for_other_dns_transport_or_http_errors(self):
        for error in (URLError(socket.gaierror(socket.EAI_NONAME, "permanent")),
                      URLError(OSError(socket.EAI_AGAIN, "not a resolver error")),
                      socket.gaierror(socket.EAI_AGAIN, "not wrapped"),
                      URLError("temporary failure"), TimeoutError(), URLError(TimeoutError()),
                      ConnectionResetError(), URLError(ConnectionResetError()),
                      HTTPError("https://relay.invalid", 503, "unavailable", {}, None),
                      HTTPError("https://relay.invalid", 307, "redirect", {}, None),
                      HTTPError("https://relay.invalid", 429, "limited", {}, None)):
            with self.subTest(kind=type(error).__name__):
                configure()
                self.fetch.reset_mock()
                self.fetch.side_effect = [error, response()]
                self.assertFalse(search("공개 정보")["ok"])
                self.fetch.assert_called_once()

    async def test_response_read_is_never_retried_even_for_wrapped_resolver_error(self):
        class BrokenBody(io.BytesIO):
            def read(self, *args):
                raise URLError(socket.gaierror(socket.EAI_AGAIN, "late"))
        body = BrokenBody()
        self.fetch.side_effect = [body, response()]
        self.assertFalse(search("공개 정보")["ok"])
        self.assertTrue(body.closed)
        self.fetch.assert_called_once()

    async def test_reject_private_or_malformed_arguments_before_io(self):
        configure(dict(user_name="가상성명", document_search=dict(use_memory=True,
                       documents=[{"name": "모의비공개.pdf"}])))
        for query in [None, "x", "x" * 161, "하나\n둘", "하나\t둘", "공개\u200b검색", "가 상 성 명 소식",
                      "id 한", "synthetic-key", "전화 ０１０-００００-００００", "가상로 123", "비밀 키",
                      "foo@example.invalid", "사내 문서", "모의비공개 주요 내용", "abc.pdf",
                      "내 이름 찾아줘", "내일 10시 내 일정", "Bearer 0000", "sk-fake",
                      "https://example.invalid", "127.0.0.1", "000101-3000000"]:
            with self.subTest(query=query):
                self.assertFalse(search(query)["ok"])
        for bad in [[], None, {}, dict(query="주제", transcript="hidden")]:
            self.assertFalse(tools.execute("search_web", bad)["ok"])
        self.fetch.assert_not_called()

    async def test_repeated_and_parallel_calls_share_one_session_limit(self):
        def busy(*a, **kw):
            self.assertEqual(search("다른 주제")["code"], "limited")
            return response()
        self.fetch.side_effect = busy
        self.assertTrue(search("Test   Topic")["ok"])
        self.fetch.side_effect = lambda *a, **kw: response()
        self.assertEqual(search("test topic")["code"], "duplicate")
        for keyword in ("경제 지표", "오늘 기상", "과학 뉴스"):
            self.assertTrue(search(keyword)["ok"])
        self.assertEqual(search("추가 검색")["code"], "limited")
        self.assertEqual(self.fetch.call_count, 4)
        configure()
        self.assertTrue(search("오늘 기상")["ok"])

    async def test_http_and_untrusted_data_never_return_error_details_or_actions(self):
        for payload in [TimeoutError("hidden"), HTTPError("hidden", 429, "hidden", {}, None),
                        response(ok=False, code="hidden", message="hidden"),
                        response(sources=[]), response(sources=[dict(title="hidden", url="file:///bad")]),
                        io.BytesIO(b"{hidden"), io.BytesIO(b"x" * 32769)]:
            configure()
            self.fetch.side_effect = [payload]
            result = search("공개 정보")
            self.assertFalse(result["ok"])
            self.assertNotIn("hidden", str(result))
        self.fetch.reset_mock()
        for host in ("http://remote.invalid", "https://name@relay.example", "https://x.invalid?hidden"):
            tools.set_memory_server_config(host, "synthetic", "key")
            self.assertFalse(search("공개 검색")["ok"])
        self.fetch.assert_not_called()

    async def test_document_only_suppresses_search_in_prompt_registry_and_execution(self):
        for access in (True, False):
            user = {"document_search": {"use_memory": access, "documents": []}}
            configure(user)
            prompt, _ = build_instructions({"user": user, "text": "synthetic"})
            self.assertEqual("search_web" in prompt, access)
            self.assertEqual("search_web" in {t["name"] for t in tools.session_tools()}, access)
            self.assertEqual((await asyncio.to_thread(search, "공개 검색"))["ok"], access)
        self.fetch.assert_called_once()
        self.assertIn("search_web", build_instructions(None)[0])

    async def test_live_waits_for_completion_and_drops_cancelled_calls(self):
        from live_session import _LiveSession
        for blocked, cancelled in [(True, False), (False, True), (False, False)]:
            configure({"document_search": {"use_memory": not blocked}})
            client = Mock(send_event=AsyncMock())
            session = _LiveSession(client, None, 30, ui=None, gesture=None, shared_gesture=False,
                                   controls=None, on_transcript=None, response_latency=None)
            self.assertEqual("search_web" in session.allowed_tools, not blocked)
            async def event(kind, **kw):
                await session.handle_event(dict(type="response.event", delegation_id="test",
                                                  event=dict(type="response." + kind, **kw)))
            await event("created", response={"id": "r"})
            item = dict(type="function_call", name="search_web", call_id="c",
                        arguments=json.dumps({"query": "공개 검색"}))
            await event("output_item.done", item=item)
            await asyncio.sleep(0)
            self.fetch.assert_not_called()
            if cancelled:
                await event("cancelled", response={"id": "r"})
            for _ in range(2):
                await event("completed", response={"id": "r", "status": "completed"})
            await asyncio.gather(*tuple(session.tool_tasks))
            if cancelled:
                client.send_event.assert_not_awaited()
            else:
                events = [call.args[0] for call in client.send_event.await_args_list]
                self.assertEqual([e["type"] for e in events], ["response.item.create", "response.create"])
                self.assertEqual(json.loads(events[0]["item"]["output"])["ok"], not blocked)
        self.fetch.assert_called_once()

    async def test_realtime_ignores_cancelled_and_repeated_calls(self):
        import console_session
        from test_farewell_session import FakeClient, FakeAudio, until
        client = FakeClient()
        self.enterContext(patch.object(console_session, "poll_console_command", return_value=None))
        task = asyncio.create_task(console_session.run_console_session(client, FakeAudio(), 60, False))
        try:
            await until(lambda: client.connect.await_count)
            for status in ("cancelled", "completed", "completed"):
                call = dict(type="function_call", name="search_web", call_id="call",
                            arguments=json.dumps({"query": "테스트 뉴스"}))
                await client.events.put(dict(type="response.done",
                    response=dict(id="r", status=status, output=[call])))
                await asyncio.wait_for(client.events.join(), 2)
                if status == "cancelled":
                    self.fetch.assert_not_called()
                    client.create_response.assert_not_awaited()
            self.fetch.assert_called_once()
            client.create_response.assert_awaited_once()
            result = client.send_event.await_args.args[0]["item"]
            self.assertTrue(json.loads(result["output"])["ok"])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_desktop_sessions_override_legacy_low_and_use_per_session_access(self):
        from pc_test_app.backend import Desk
        from test_conversation_voice_backend import synthetic_config
        desk = Desk()
        desk._config = synthetic_config()
        self.addAsyncCleanup(desk.close)
        self.enterContext(patch("pc_test_app.backend.ObservedAudio"))
        rt = self.enterContext(patch("console_session.run_console_session", new=AsyncMock(return_value=("sleep", [], None, None))))
        live = self.enterContext(patch("live_session.run_live_session", new=AsyncMock(return_value=("sleep", [], None, None))))
        for access in (False, True):
            data = {"text": "synthetic", "user": {"document_search": {"use_memory": access}}}
            desk.memory = Mock(return_value=Mock(verify=AsyncMock(return_value=True),
                                                 get_memory_pack=AsyncMock(return_value=data)))
            for mode in ("realtime", "live"):
                desk.session_started = time.monotonic()
                desk._session_mode = mode
                desk._session_voice_profile = dict(desk.voice_profile(mode), kind="builtin")
                await desk._real_session()
                opts = (rt if mode == "realtime" else live).await_args.args[0]._options
                self.assertEqual(opts.reasoning_effort, "medium")
                if mode == "realtime":
                    self.assertEqual("search_web" in {t["name"] for t in opts.tools}, access)
                    self.assertEqual("search_web" in opts.instructions, access)
                else:
                    self.assertEqual("search_web" in opts.backend_instructions, access)
                self.assertEqual(search("경제 지표")["ok"], access)
        self.assertEqual(self.fetch.call_count, 2)

    async def test_console_applies_document_scope_and_omits_private_logs(self):
        import main
        from test_conversation_voice_backend import synthetic_config
        config = synthetic_config()
        config.output_mode = "realtime_audio"
        config.profile_name = "pc"
        config.profile.wake_engine = "sherpa"
        ui = Mock(character_id="study")
        ui.take_character_request.return_value = None
        context = {"text": "synthetic memory", "user": {"document_search": {"use_memory": False}}}
        self.enterContext(patch.dict("os.environ", {"MINDMATE_PROACTIVE_ENABLED": "0",
                                                    "MINDMATE_PROMPT_LOG_DIR": ""}))
        self.enterContext(patch.object(main, "MemoryServerClient", return_value=Mock(
            enabled=True, verify=AsyncMock(return_value=True), get_memory_pack=AsyncMock(return_value=context))))
        self.enterContext(patch.object(main, "create_wakeword_detector"))
        self.enterContext(patch.object(main, "SoundDeviceAudioIO"))
        self.enterContext(patch.object(main.GestureInput, "from_env", return_value=None))
        self.enterContext(patch.object(main, "wait_for_wake", new=AsyncMock(return_value="synthetic wake")))
        runner = self.enterContext(patch.object(main, "run_console_session",
            new=AsyncMock(return_value=("exit", [], None, None))))
        self.enterContext(patch.object(main.Path, "write_text", side_effect=AssertionError("unexpected log")))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            await main._run(config, ui)
        options = runner.await_args.args[0]._options
        self.assertNotIn("search_web", {tool["name"] for tool in options.tools})
        self.assertFalse(search("경제 지표")["ok"])
        self.fetch.assert_not_called()
        self.assertNotIn("synthetic", output.getvalue())
        self.assertNotIn(config.memory_server_url, output.getvalue())
