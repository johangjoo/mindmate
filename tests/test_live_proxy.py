"""Live transport tests: mock sockets, quota and auth; no DB/provider calls."""
import asyncio
import base64
from contextlib import nullcontext
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, HTTPException, WebSocketDisconnect
from fastapi.testclient import TestClient

from server import live_proxy as live
from server.pilot_realtime import reserve as shared_reserve
from src.tools import TOOL_DEFINITIONS


# Published Live presets, independently listed to catch accidental omissions.
LIVE_PRESETS = (
    "alloy", "ash", "ballad", "beacon", "bossa", "brise", "calandria", "cedar",
    "cinder", "compas", "coral", "delta", "destello", "echo", "flitz", "gleam",
    "halo", "harema", "hornero", "juni", "luciernaga", "marin", "meridian", "nira",
    "noeul", "nuri", "pearl", "quartz", "ripple", "sage", "shida", "shimmer",
    "sillage", "stone", "tempo", "verse", "vesper", "willow",
)
GENERATED_VOICE_ID = "voice_synthetic119"
GENERATED_VOICE = {"voice_id": GENERATED_VOICE_ID, "name": "Test generated voice",
                   "prompt": "A clear Korean voice with a measured pace."}


def voice_start(voice, **session):
    return {"type": "session.start", "session": {
        **session, "audio": {"output": {"voice": voice}},
    }}


class Notebook:
    def __init__(self, key="notebook-user-key"):
        self.headers = {} if key is None else {"x-api-key": key}
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.sent = []
        self.closed = []
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def receive(self):
        return await self.incoming.get()

    async def send_json(self, event):
        self.sent.append(event)
        self.outgoing.put_nowait(event)

    async def close(self, code=1000):
        self.closed.append(code)

    def send(self, event):
        self.incoming.put_nowait({"type": "websocket.receive", "text": json.dumps(event)})

    def disconnect(self):
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})

    async def next(self, kind):
        async def receive():
            while True:
                item = await self.outgoing.get()
                if item["type"] == kind:
                    return item
        return await asyncio.wait_for(receive(), 2)


class Provider:
    def __init__(self, *, auto_start=True, auto_close=True):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        self.auto_start = auto_start
        self.auto_close = auto_close
        self.recv_cancelled = False

    async def send(self, raw):
        event = json.loads(raw)
        self.sent.append(event)
        if event["type"] == "session.start" and self.auto_start:
            self.emit({"type": "session.started", "session": {"id": "live_test", **event["session"]}})
        if event["type"] == "session.close" and self.auto_close:
            self.emit({"type": "session.closed", "usage": {"seconds": 15}, "reason": "close_requested"})

    async def recv(self):
        try:
            event = await self.incoming.get()
        except asyncio.CancelledError:
            self.recv_cancelled = True
            raise
        if isinstance(event, Exception):
            raise event
        return json.dumps(event)

    def emit(self, event):
        self.incoming.put_nowait(event)

    async def close(self):
        self.closed = True


class ValidationTests(unittest.TestCase):
    def test_server_owns_canonical_tools_and_defaults_without_mutation(self):
        before = deepcopy(TOOL_DEFINITIONS)
        event = live.validate_start({"type": "session.start", "session": {}})
        session = event["session"]
        self.assertEqual(session["model"], "gpt-live-1.1")
        self.assertEqual(session["audio"]["output"]["voice"], "noeul")
        self.assertIs(session["store"], False)
        backend = session["delegation"]["responses"]
        self.assertEqual(backend["model"], "gpt-6-luna")
        self.assertEqual(backend["reasoning"], {"effort": "medium"})
        self.assertEqual(len(backend["tools"]), 10)
        self.assertIn("search_web", {tool["name"] for tool in backend["tools"]})
        self.assertTrue(all(tool["type"] == "function" and tool["strict"] is False for tool in backend["tools"]))
        backend["tools"][0]["parameters"]["properties"]["injected"] = {}
        self.assertEqual(TOOL_DEFINITIONS, before)

    def test_legacy_low_medium_and_omitted_reasoning_all_forward_medium(self):
        for backend in [{}, {"reasoning": {"effort": "low"}},
                        {"reasoning": {"effort": "medium"}}]:
            with self.subTest(backend=backend):
                event = {"type": "session.start", "session": {
                    "delegation": {"responses": deepcopy(backend)}}}
                before = deepcopy(event)
                result = live.validate_start(event)["session"]["delegation"]["responses"]
                self.assertEqual(result["reasoning"], {"effort": "medium"})
                self.assertEqual(event, before)

    def test_other_reasoning_and_extra_options_are_rejected(self):
        for reasoning in [{"effort": "high"}, {"effort": "none"}, {"effort": "minimal"},
                          {"effort": "medium", "summary": "auto"}, {}, None, "medium", [],
                          {"effort": ["medium"]}, {"effort": True}]:
            with self.subTest(reasoning=reasoning), self.assertRaises(live.InvalidEvent):
                live.validate_start({"type": "session.start", "session": {
                    "delegation": {"responses": {"reasoning": reasoning}}}})

    def test_clients_cannot_supply_builtin_or_function_search_tools(self):
        for tools in [[{"type": "web_search"}], [{"type": "web_search_preview"}],
                      [tool for tool in TOOL_DEFINITIONS if tool["name"] == "search_web"]]:
            with self.subTest(tools=tools), self.assertRaises(live.InvalidEvent):
                live.validate_start({"type": "session.start", "session": {
                    "delegation": {"responses": {"tools": tools}}}})

    def test_startup_text_history_preserves_memory_and_assistant_text(self):
        history = [{"type": "message", "role": role, "content": [{"type": kind, "text": "기억 및 이전 발화"}]}
                   for role, kind in [("developer", "input_text"), ("user", "input_text"), ("assistant", "output_text")]]
        event = {"type": "session.start", "session": {"instructions": "한국어로 답변", "input": history,
                 "audio": {"output": {"voice": "marin"}}}}
        result = live.validate_start(event)
        self.assertEqual(result["session"]["input"], history)
        self.assertEqual(result["session"]["instructions"], "한국어로 답변")
        self.assertEqual(result["session"]["audio"]["output"]["voice"], "marin")

    def test_all_38_live_presets_keep_server_owned_configuration(self):
        self.assertEqual(set(live.LIVE_VOICES), set(LIVE_PRESETS))
        self.assertEqual(len(live.LIVE_VOICES), 38)
        resolver = Mock(side_effect=AssertionError("A preset must not resolve a private voice"))
        for voice in LIVE_PRESETS:
            with self.subTest(voice=voice):
                start = live.validate_start(voice_start(voice), resolve_voice=resolver)["session"]
                self.assertEqual(start["audio"]["output"]["voice"], voice)
                self.assertEqual(start["audio"]["format"], {"type": "audio/pcm", "rate": 24000})
                self.assertEqual(start["model"], "gpt-live-1.1")
                self.assertIs(start["store"], False)
                backend = start["delegation"]["responses"]
                self.assertEqual(backend["model"], "gpt-6-luna")
                self.assertEqual(backend["reasoning"], {"effort": "medium"})
                self.assertEqual(backend["tool_choice"], "auto")
                self.assertEqual(backend["tools"], [dict(tool, strict=False) for tool in TOOL_DEFINITIONS])
        resolver.assert_not_called()

    def test_owned_generated_voice_adds_server_prompt_only_to_live_instructions(self):
        record = deepcopy(GENERATED_VOICE)
        resolver = Mock(return_value=record)
        event = voice_start({"id": GENERATED_VOICE_ID}, instructions="Original conversation instructions",
                            delegation={"responses": {"instructions": "Private backend memory"}})
        before = deepcopy(event)
        result = live.validate_start(event, resolve_voice=resolver)["session"]
        resolver.assert_called_once_with(GENERATED_VOICE_ID)
        self.assertEqual(result["audio"]["output"]["voice"], {"id": GENERATED_VOICE_ID})
        self.assertTrue(result["instructions"].startswith("Original conversation instructions"))
        self.assertTrue(result["instructions"].endswith("Voice description:\n" + record["prompt"]))
        self.assertEqual(result["delegation"]["responses"]["instructions"], "Private backend memory")
        self.assertEqual(event, before)
        self.assertEqual(record, GENERATED_VOICE)

    def test_generated_voice_requires_exact_id_object_and_resolver(self):
        resolver = Mock(return_value=GENERATED_VOICE)
        invalid = ["unknown", "Noeul", "", GENERATED_VOICE_ID, None, [], {}, {"id": ""},
                   {"id": "noeul"}, {"id": 123}, {"id": "voice_../other"},
                   {"id": GENERATED_VOICE_ID, "prompt": "client override"},
                   {"id": GENERATED_VOICE_ID, "name": "client override"},
                   {"id": GENERATED_VOICE_ID, "headers": {"Authorization": "private"}}]
        for voice in invalid:
            with self.subTest(voice=voice), self.assertRaises(live.InvalidEvent):
                live.validate_start(voice_start(voice), resolve_voice=resolver)
        resolver.assert_not_called()
        with self.assertRaises(live.InvalidEvent):
            live.validate_start(voice_start({"id": GENERATED_VOICE_ID}))

    def test_generated_voice_resolution_errors_are_normalized_without_details(self):
        for failure in [HTTPException(404, "private owner and voice path"),
                        HTTPException(409, "private voice is not ready"),
                        ValueError("private voice record")]:
            with self.subTest(failure=type(failure).__name__):
                with self.assertRaises(live.InvalidEvent) as caught:
                    live.validate_start(voice_start({"id": GENERATED_VOICE_ID}),
                                        resolve_voice=Mock(side_effect=failure))
                self.assertNotIn("private", str(caught.exception))

    def test_generated_prompt_counts_toward_total_instruction_limit(self):
        resolver = Mock(return_value=GENERATED_VOICE)
        probe = live.validate_start(voice_start({"id": GENERATED_VOICE_ID}, instructions="x"),
                                    resolve_voice=resolver)
        added = len(probe["session"]["instructions"]) - 1
        at_limit = voice_start({"id": GENERATED_VOICE_ID},
                              instructions="x" * (live.MAX_INSTRUCTION_CHARS - added))
        result = live.validate_start(at_limit, resolve_voice=resolver)
        self.assertEqual(len(result["session"]["instructions"]), live.MAX_INSTRUCTION_CHARS)
        at_limit["session"]["instructions"] += "x"
        with self.assertRaises(live.InvalidEvent):
            live.validate_start(at_limit, resolve_voice=resolver)

    def test_generated_voice_cannot_override_fixed_backend_tools_or_model(self):
        forbidden = [{"model": "gpt-6-sol"}, {"reasoning": {"effort": "high"}},
                     {"tools": [{"type": "web_search"}]}, {"tool_choice": "required"}]
        for backend in forbidden:
            with self.subTest(backend=backend), self.assertRaises(live.InvalidEvent):
                live.validate_start(voice_start({"id": GENERATED_VOICE_ID},
                                    delegation={"type": "responses", "responses": backend}),
                                    resolve_voice=Mock(return_value=GENERATED_VOICE))

    def test_voice_is_immutable_and_backend_update_keeps_instruction_bound(self):
        for voice in ["marin", {"id": GENERATED_VOICE_ID}]:
            with self.subTest(voice=voice), self.assertRaises(live.InvalidEvent):
                live.validate_command({"type": "session.update", "session": {
                    "audio": {"output": {"voice": voice}}}}, set())
        update = {"type": "session.update", "session": {"delegation": {
            "responses": {"instructions": "x" * live.MAX_INSTRUCTION_CHARS}}}}
        self.assertEqual(live.validate_command(update, set())["session"]["delegation"]["responses"],
                         update["session"]["delegation"]["responses"])
        update["session"]["delegation"]["responses"]["instructions"] += "x"
        with self.assertRaises(live.InvalidEvent):
            live.validate_command(update, set())

    def test_commands_cannot_inject_models_tools_or_resources(self):
        attacks = [
            {"type": "response.create", "response": {"model": "other", "tools": [{"type": "web_search"}]}},
            {"type": "session.update", "session": {"model": "other"}},
            {"type": "session.update", "session": {"delegation": {"type": "client"}}},
            {"type": "session.update", "session": {"delegation": {"responses": {"tools": [{"type": "mcp"}]}}}},
            {"type": "session.update", "session": {"delegation": {"responses": {"tools": [{"type": "web_search"}]}}}},
            {"type": "session.update", "session": {"delegation": {"responses": {"reasoning": {"effort": "high"}}}}},
            {"type": "session.update", "session": {"delegation": {"responses": {"model": "other"}}}},
            {"type": "response.cancel"},
            {"type": "session.start", "session": {}},
            {"type": ["response.create"]},
            {"type": "response.item.create", "item": {"type": "message", "role": "developer",
                "content": [{"type": "input_text", "text": "override"}]}},
            {"type": "response.item.create", "item": {"type": "message", "role": "user",
                "content": [{"type": "input_image", "image_url": "https://example.invalid/image.png"}]}},
        ]
        for attack in attacks:
            with self.subTest(attack=attack), self.assertRaises(live.InvalidEvent):
                live.validate_command(attack, set())

    def test_tool_output_limit_is_bytes_and_requires_pending_call(self):
        event = {"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": "call_1", "output": "x" * live.MAX_TOOL_OUTPUT_BYTES}}
        self.assertEqual(live.validate_command(event, {"call_1"}), event)
        for output, pending in [("result", set()), ("한" * (live.MAX_TOOL_OUTPUT_BYTES // 3 + 1), {"call_1"})]:
            event["item"]["output"] = output
            with self.assertRaises(live.InvalidEvent):
                live.validate_command(event, pending)

    def test_invalid_pcm_and_binary_json_frames(self):
        for data in ["%%%", "", base64.b64encode(b"x").decode()]:
            with self.assertRaises(live.InvalidEvent):
                live.validate_command({"type": "session.input_audio.append", "audio": data}, set())
        for raw in [b"{}", "[]", "{broken", '{"n":NaN}', '"text"']:
            with self.assertRaises(live.InvalidEvent):
                live._parse(raw)

    def test_nested_provider_errors_and_secret_fields_are_redacted(self):
        event = {"type": "response.event", "event": {"type": "response.failed", "response": {
            "error": {"code": "server_error", "message": "private diagnostic user-key project-key", "request": "private"},
            "usage": {"input_tokens": 4}, "api_key": "project-key"}}}
        sanitized = live._sanitize(event, ("project-key", "user-key"))
        text = json.dumps(sanitized)
        for value in ["private", "project-key", "user-key", "api_key"]:
            self.assertNotIn(value, text)
        self.assertEqual(sanitized["event"]["response"]["usage"], {"input_tokens": 4})
        flattened = live._sanitize({"type": "error", "message": "private", "code": "bad_request"}, ())
        self.assertNotIn("private", json.dumps(flattened))

    def test_redirects_are_never_followed(self):
        error = RuntimeError("redirect response")
        self.assertIs(live._NoRedirectConnect.process_redirect(None, error), error)


class VoiceCreationAuthorizationTests(unittest.TestCase):
    def authorize(self, row, *, enrolled="", allowed=True, user_id="tester"):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = row
        get_conn = Mock(side_effect=lambda: nullcontext(conn))
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": enrolled}), \
                patch.object(live, "reserve") as reserve:
            if allowed:
                live.authorize_voice_creation(get_conn, user_id)
            else:
                with self.assertRaises(HTTPException) as caught:
                    live.authorize_voice_creation(get_conn, user_id)
                self.assertEqual(caught.exception.status_code, 403)
            reserve.assert_not_called()
        get_conn.assert_called_once_with()
        conn.execute.assert_called_once()
        sql, parameters = conn.execute.call_args.args
        self.assertEqual(" ".join(sql.split()).lower(),
                         "select enabled from pilot_realtime_grants where user_id = %s")
        self.assertEqual(parameters, (user_id,))
        conn.commit.assert_not_called()
        conn.rollback.assert_not_called()

    def test_enabled_existing_grant_authorizes_without_quota_or_writes(self):
        self.authorize({"enabled": True})

    def test_disabled_existing_grant_cannot_be_reenabled_by_environment(self):
        self.authorize({"enabled": False}, enrolled="other,tester", allowed=False)

    def test_missing_grant_requires_explicit_exact_enrollment(self):
        for enrolled in ["", "other", "tester-extra", "prefix-tester", "*"]:
            with self.subTest(enrolled=enrolled):
                self.authorize(None, enrolled=enrolled, allowed=False)
        self.authorize(None, enrolled=" other, tester , ")

    def test_missing_other_account_does_not_inherit_an_enrolled_users_permission(self):
        self.authorize(None, enrolled="tester", allowed=False, user_id="other")


class WebSocketRouteTests(unittest.TestCase):
    def test_real_route_uses_header_auth_and_forwards_final_usage(self):
        app = FastAPI()
        auth = Mock()
        provider = Provider()
        app.include_router(live.create_router(lambda: nullcontext(Mock()), auth))
        with patch.object(live, "_connect", AsyncMock(return_value=provider)), \
                patch.object(live, "reserve"), patch.dict("os.environ", {"OPENAI_API_KEY": "synthetic-project-key"}):
            with TestClient(app).websocket_connect("/users/tester/live/session", headers={"X-API-Key": "synthetic-user-key"}) as socket:
                socket.send_json({"type": "session.start", "session": {}})
                self.assertEqual(socket.receive_json()["type"], "session.started")
                socket.send_json({"type": "session.close"})
                self.assertEqual(socket.receive_json()["type"], "session.closed")
        auth.assert_called_once_with("tester", "synthetic-user-key")
        self.assertTrue(provider.closed)

    def test_route_denies_auth_before_handshake_without_provider(self):
        app = FastAPI()
        auth = Mock(side_effect=HTTPException(401, "private"))
        app.include_router(live.create_router(Mock(), auth))
        with patch.object(live, "_connect") as connect, patch.object(live, "reserve") as reserve:
            with self.assertRaises(WebSocketDisconnect) as caught:
                with TestClient(app).websocket_connect("/users/other/live/session"):
                    self.fail("Unauthenticated WebSocket accepted")
        self.assertEqual(caught.exception.code, 4401)
        auth.assert_called_once_with("other", None)
        connect.assert_not_called()
        reserve.assert_not_called()


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.provider = Provider()
        self.connect = AsyncMock(return_value=self.provider)
        self.reserve = Mock()
        self.conn = Mock()
        self.get_conn = Mock(side_effect=lambda: nullcontext(self.conn))
        self.auth_threads = []
        def authenticate(user_id, key):
            self.auth_threads.append(threading.get_ident())
            if user_id != "tester" or key != "notebook-user-key":
                raise HTTPException(401, "private authentication detail")
        self.auth = Mock(side_effect=authenticate)
        self.endpoint = live.create_router(self.get_conn, self.auth).routes[0].endpoint
        self.tasks = []
        for patcher in [patch.object(live, "_connect", self.connect), patch.object(live, "reserve", self.reserve),
                        patch.dict("os.environ", {"OPENAI_API_KEY": "server-project-key",
                                                   "MINDMATE_LIVE_ENROLL_USERS": ""})]:
            patcher.start()
            self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def launch(self, notebook=None, *, user_id="tester", start=None):
        notebook = notebook or Notebook()
        if start is not False:
            notebook.send(start if start is not None else {"type": "session.start", "session": {}})
        task = asyncio.create_task(self.endpoint(notebook, user_id))
        self.tasks.append(task)
        return notebook, task

    async def finish(self, notebook, task):
        notebook.send({"type": "session.close"})
        await asyncio.wait_for(task, 2)

    async def test_owned_generated_voice_resolves_off_loop_before_quota_and_connect(self):
        order, resolver_threads = [], []
        def resolve(user_id, voice_id):
            resolver_threads.append(threading.get_ident())
            order.append("resolve")
            return deepcopy(GENERATED_VOICE)
        def reserve(conn, user_id):
            order.append("reserve")
        def connect(key):
            order.append("connect")
            return self.provider
        voice_service = Mock()
        voice_service.resolve_voice.side_effect = resolve
        self.reserve.side_effect = reserve
        self.connect.side_effect = connect
        self.endpoint = live.create_router(self.get_conn, self.auth,
                                          voice_service=voice_service).routes[0].endpoint
        client, task = self.launch(start=voice_start({"id": GENERATED_VOICE_ID},
                                                   instructions="Speak Korean."))
        await client.next("session.started")
        await self.finish(client, task)
        voice_service.resolve_voice.assert_called_once_with("tester", GENERATED_VOICE_ID)
        self.assertEqual(order, ["resolve", "reserve", "connect"])
        self.assertTrue(all(thread != threading.get_ident() for thread in resolver_threads))
        forwarded = self.provider.sent[0]["session"]
        self.assertEqual(forwarded["audio"]["output"]["voice"], {"id": GENERATED_VOICE_ID})
        self.assertTrue(forwarded["instructions"].endswith("Voice description:\n" + GENERATED_VOICE["prompt"]))
        self.assertEqual(client.sent[-1]["type"], "session.closed")

    async def test_foreign_missing_or_unready_voice_never_enrolls_or_consumes_quota(self):
        for failure in [HTTPException(404, "private foreign voice"),
                        HTTPException(409, "private processing voice"),
                        ValueError("private missing voice")]:
            with self.subTest(failure=type(failure).__name__):
                voice_service = Mock()
                voice_service.resolve_voice.side_effect = failure
                self.endpoint = live.create_router(self.get_conn, self.auth,
                                                  voice_service=voice_service).routes[0].endpoint
                with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": "tester"}):
                    client, task = self.launch(start=voice_start({"id": GENERATED_VOICE_ID}))
                    await asyncio.wait_for(task, 2)
                voice_service.resolve_voice.assert_called_once_with("tester", GENERATED_VOICE_ID)
                self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
                self.assertNotIn("private", json.dumps(client.sent))
        self.get_conn.assert_not_called()
        self.conn.execute.assert_not_called()
        self.reserve.assert_not_called()
        self.connect.assert_not_called()

    async def test_generated_prompt_overflow_never_enrolls_or_connects(self):
        voice_service = Mock()
        voice_service.resolve_voice.return_value = deepcopy(GENERATED_VOICE)
        self.endpoint = live.create_router(self.get_conn, self.auth,
                                          voice_service=voice_service).routes[0].endpoint
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": "tester"}):
            client, task = self.launch(start=voice_start({"id": GENERATED_VOICE_ID},
                                                       instructions="x" * live.MAX_INSTRUCTION_CHARS))
            await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
        self.get_conn.assert_not_called()
        self.reserve.assert_not_called()
        self.connect.assert_not_called()

    async def test_preset_skips_private_voice_lookup_and_runtime_voice_change_is_blocked(self):
        voice_service = Mock()
        voice_service.resolve_voice.side_effect = AssertionError("Unexpected private voice lookup")
        self.endpoint = live.create_router(self.get_conn, self.auth,
                                          voice_service=voice_service).routes[0].endpoint
        client, task = self.launch(start=voice_start("willow"))
        await client.next("session.started")
        attack = {"type": "session.update", "session": {
            "audio": {"output": {"voice": {"id": GENERATED_VOICE_ID}}}}}
        client.send(attack)
        await asyncio.wait_for(task, 2)
        self.assertNotIn(attack, self.provider.sent)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
        voice_service.resolve_voice.assert_not_called()
        self.assertTrue(self.provider.closed)

    async def test_authentication_and_user_scope_precede_accept_and_quota(self):
        for notebook, user_id in [(Notebook(None), "tester"), (Notebook("wrong-key"), "tester"), (Notebook(), "other")]:
            client, task = self.launch(notebook, user_id=user_id)
            await asyncio.wait_for(task, 2)
            self.assertFalse(client.accepted)
            self.assertEqual(client.closed, [4401])
            self.assertEqual(client.sent, [])
        self.reserve.assert_not_called()
        self.connect.assert_not_called()
        self.get_conn.assert_not_called()
        self.assertTrue(all(thread != threading.get_ident() for thread in self.auth_threads))

    async def test_invalid_starts_never_reserve_or_connect(self):
        invalid_sessions = [
            {"model": "gpt-realtime-2.1"}, {"store": True}, {"audio": {"output": {"voice": "other"}}},
            {"audio": {"format": {"type": "audio/pcm", "rate": 16000}}},
            {"delegation": {"type": "client"}},
            {"delegation": {"responses": {"model": "gpt-6-sol"}}},
            {"delegation": {"responses": {"reasoning": {"effort": "high"}}}},
            {"delegation": {"responses": {"tools": [{"type": "web_search"}]}}},
            {"delegation": {"responses": {"tools": deepcopy(TOOL_DEFINITIONS)}}},
            {"headers": {"Authorization": "private"}},
            {"input": [{"type": "message", "role": "user", "content": [{"type": "input_image"}]}]},
        ]
        for session in invalid_sessions:
            with self.subTest(session=session):
                client, task = self.launch(start={"type": "session.start", "session": session})
                await asyncio.wait_for(task, 2)
                self.assertEqual(client.sent[0]["error"]["code"], "invalid_live_event")
        self.reserve.assert_not_called()
        self.connect.assert_not_called()

    async def test_missing_server_key_does_not_consume_quota(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            client, task = self.launch()
            await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[0]["error"]["code"], "live_not_configured")
        self.reserve.assert_not_called()
        self.connect.assert_not_called()

    async def test_shared_grant_and_quota_rejections_never_connect(self):
        for status, code in [(403, "live_not_enabled"), (429, "live_quota_exceeded")]:
            self.reserve.side_effect = HTTPException(status, "private database detail")
            client, task = self.launch()
            await asyncio.wait_for(task, 2)
            self.assertEqual(client.sent[0]["error"]["code"], code)
            self.assertNotIn("private", json.dumps(client.sent))
        self.connect.assert_not_called()
        self.assertEqual(self.reserve.call_args.args, (self.conn, "tester"))

    async def test_explicit_enrollment_insert_then_shared_reserve_in_one_transaction(self):
        self.reserve.side_effect = shared_reserve
        self.conn.execute.side_effect = [Mock(), Mock(fetchone=Mock(return_value={"user_id": "tester"}))]
        transaction = Mock()
        transaction.__enter__ = Mock(return_value=self.conn)
        transaction.__exit__ = Mock(return_value=False)
        self.get_conn.side_effect = lambda: transaction
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": " other, tester , "}):
            client, task = self.launch()
            await client.next("session.started")
            await self.finish(client, task)
        queries = self.conn.execute.call_args_list
        self.assertEqual(len(queries), 2)
        insert, update = (" ".join(call.args[0].split()) for call in queries)
        self.assertEqual(insert, "INSERT INTO pilot_realtime_grants (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING")
        self.assertTrue(update.startswith("UPDATE pilot_realtime_grants SET"))
        self.assertIn("issued + 1", update)
        self.assertTrue(all(call.args[1] == ("tester",) for call in queries))
        self.get_conn.assert_called_once()
        transaction.__enter__.assert_called_once()
        transaction.__exit__.assert_called_once_with(None, None, None)

    async def test_unlisted_missing_grant_is_not_created(self):
        self.reserve.side_effect = shared_reserve
        self.conn.execute.return_value.fetchone.return_value = None
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": "other,tester-extra,*"}):
            client, task = self.launch()
            await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "live_not_enabled")
        self.assertEqual(self.conn.execute.call_count, 2)
        self.assertTrue(all("INSERT" not in call.args[0] for call in self.conn.execute.call_args_list))
        self.connect.assert_not_called()

    async def test_enrollment_never_reactivates_disabled_grant(self):
        self.reserve.side_effect = shared_reserve
        self.conn.execute.side_effect = [Mock(rowcount=0), Mock(fetchone=Mock(return_value=None)),
                                         Mock(fetchone=Mock(return_value=None))]
        transaction = Mock()
        transaction.__enter__ = Mock(return_value=self.conn)
        transaction.__exit__ = Mock(return_value=False)
        self.get_conn.side_effect = lambda: transaction
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": "tester"}):
            client, task = self.launch()
            await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "live_not_enabled")
        insert = " ".join(self.conn.execute.call_args_list[0].args[0].split())
        self.assertTrue(insert.endswith("ON CONFLICT (user_id) DO NOTHING"))
        self.assertNotIn("enabled", insert)
        self.assertNotIn("issued", insert)
        self.assertIs(transaction.__exit__.call_args.args[0], HTTPException)
        self.connect.assert_not_called()

    async def test_existing_pilot_without_enrollment_keeps_shared_quota(self):
        self.reserve.side_effect = shared_reserve
        self.conn.execute.return_value.fetchone.return_value = {"user_id": "tester"}
        client, task = self.launch()
        await client.next("session.started")
        await self.finish(client, task)
        self.assertEqual(self.conn.execute.call_count, 1)
        self.assertTrue(self.conn.execute.call_args.args[0].lstrip().startswith("UPDATE"))

    async def test_enrolled_existing_grant_keeps_quota_and_cooldown_rejection(self):
        self.reserve.side_effect = shared_reserve
        self.conn.execute.side_effect = [Mock(rowcount=0), Mock(fetchone=Mock(return_value=None)),
                                         Mock(fetchone=Mock(return_value={"enabled": True}))]
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": "tester"}):
            client, task = self.launch()
            await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "live_quota_exceeded")
        update = self.conn.execute.call_args_list[1].args[0]
        self.assertIn("issued < 20", update)
        self.assertIn("INTERVAL '10 seconds'", update)
        self.connect.assert_not_called()

    async def test_invalid_start_cannot_enroll_an_allowed_user(self):
        with patch.dict("os.environ", {"MINDMATE_LIVE_ENROLL_USERS": "tester"}):
            client, task = self.launch(start={"type": "session.start", "session": {"model": "other"}})
            await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
        self.conn.execute.assert_not_called()
        self.get_conn.assert_not_called()
        self.reserve.assert_not_called()
        self.connect.assert_not_called()

    async def test_pcm_transcripts_backend_usage_and_graceful_final_usage(self):
        client, task = self.launch()
        await client.next("session.started")
        self.connect.assert_awaited_once_with("server-project-key")
        self.reserve.assert_called_once_with(self.conn, "tester")
        audio = {"type": "session.input_audio.append", "audio": base64.b64encode(b"\0\0" * 240).decode()}
        client.send(audio)
        self.provider.emit({"type": "session.input_transcript.delta", "delta": "내일 ", "start_ms": 0, "end_ms": 100})
        self.provider.emit({"type": "session.output_audio.delta", "delta": audio["audio"]})
        usage = {"type": "response.event", "delegation_id": "delegation_1", "event": {
            "type": "response.completed", "response": {"usage": {"input_tokens": 123}, "output": []}}}
        self.provider.emit(usage)
        cumulative = {"type": "session.usage.updated", "usage": {"seconds": 12},
                      "context_window": {"usage_ratio": 0.42}}
        self.provider.emit(cumulative)
        self.assertEqual((await client.next("session.input_transcript.delta"))["delta"], "내일 ")
        await client.next("response.event")
        self.assertEqual(await client.next("session.usage.updated"), cumulative)
        await self.finish(client, task)
        self.assertIn(audio, self.provider.sent)
        self.assertIn(usage, client.sent)
        self.assertEqual(client.sent[-1]["usage"], {"seconds": 15})
        self.assertEqual(client.sent[-1]["reason"], "close_requested")
        self.assertEqual(sum(event["type"] == "session.close" for event in self.provider.sent), 1)
        self.assertTrue(self.provider.closed)
        self.assertNotIn("server-project-key", json.dumps(client.sent))

    async def test_function_result_then_typed_text_and_continuation(self):
        client, task = self.launch()
        await client.next("session.started")
        self.provider.emit({"type": "response.event", "delegation_id": "delegation_1", "event": {
            "type": "response.output_item.done", "item": {"type": "function_call", "name": "list_tasks",
            "arguments": "{}", "call_id": "call_1"}}})
        await client.next("response.event")
        result = {"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": "call_1", "output": '{"tasks": []}'}}
        typed = {"type": "response.item.create", "item": {"type": "message", "role": "user",
                 "content": [{"type": "input_text", "text": "오늘 일정도 확인해 줘"}]}}
        for event in [result, {"type": "response.create"}, typed, {"type": "response.create"}]:
            client.send(event)
        await self.finish(client, task)
        self.assertIn(result, self.provider.sent)
        self.assertIn(typed, self.provider.sent)
        self.assertFalse(any(event["type"] == "error" for event in client.sent))

    async def test_legacy_client_can_relay_server_owned_search_result_with_medium(self):
        client, task = self.launch(start={"type": "session.start", "session": {
            "delegation": {"responses": {"reasoning": {"effort": "low"}}}}})
        await client.next("session.started")
        backend = self.provider.sent[0]["session"]["delegation"]["responses"]
        self.assertEqual(backend["reasoning"], {"effort": "medium"})
        self.assertIn("search_web", {tool["name"] for tool in backend["tools"]})
        self.provider.emit({"type": "response.event", "event": {
            "type": "response.output_item.done", "item": {
                "type": "function_call", "name": "search_web", "call_id": "search_1",
                "arguments": '{"query": "Raspberry Pi display"}'}}})
        await client.next("response.event")
        result = {"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": "search_1",
            "output": json.dumps({"ok": True, "answer": "Synthetic search answer",
                                  "sources": [{"url": "https://example.invalid/source"}]})}}
        client.send(result)
        client.send({"type": "response.create"})
        await self.finish(client, task)
        self.assertIn(result, self.provider.sent)
        self.assertFalse(any(event["type"] == "error" for event in client.sent))

    async def test_duplicate_or_invented_function_result_is_rejected(self):
        client, task = self.launch()
        await client.next("session.started")
        client.send({"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": "unknown", "output": "pretend result"}})
        await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
        self.assertFalse(any(event["type"] == "response.item.create" for event in self.provider.sent))
        self.assertTrue(self.provider.closed)

    async def test_duplicate_result_is_not_forwarded_twice(self):
        client, task = self.launch()
        await client.next("session.started")
        self.provider.emit({"type": "response.event", "event": {
            "type": "response.output_item.done", "item": {"type": "function_call", "name": "list_tasks",
            "arguments": "{}", "call_id": "call_1"}}})
        await client.next("response.event")
        result = {"type": "response.item.create", "item": {
            "type": "function_call_output", "call_id": "call_1", "output": "[]"}}
        client.send(result)
        client.send(result)
        await asyncio.wait_for(task, 2)
        self.assertEqual(sum(event == result for event in self.provider.sent), 1)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")

    async def test_instruction_append_and_backend_instruction_update(self):
        client, task = self.launch()
        await client.next("session.started")
        stop = {"type": "session.instructions.append", "event_id": "stop_1",
                "delegation_id": None, "content": "Stop speaking immediately and wait."}
        update = {"type": "session.update", "session": {"delegation": {"type": "responses",
                  "responses": {"instructions": "새 기억과 일정 조회 지침"}}}}
        client.send(stop)
        client.send(update)
        await self.finish(client, task)
        self.assertIn(stop, self.provider.sent)
        self.assertIn(update, self.provider.sent)

    async def test_runtime_override_never_reaches_provider(self):
        client, task = self.launch()
        await client.next("session.started")
        attack = {"type": "session.update", "session": {"delegation": {"responses": {
            "tools": [{"type": "mcp", "server_url": "https://example.invalid"}]}}}}
        client.send(attack)
        await asyncio.wait_for(task, 2)
        self.assertNotIn(attack, self.provider.sent)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
        self.assertTrue(self.provider.closed)

    async def test_provider_error_and_failed_connection_never_expose_credentials(self):
        client, task = self.launch()
        await client.next("session.started")
        self.provider.emit({"type": "error", "error": {"code": "responses_validation_failed",
            "message": "private provider payload server-project-key notebook-user-key", "headers": {"Authorization": "private"}}})
        event = await client.next("error")
        self.assertEqual(event["error"]["code"], "responses_validation_failed")
        await self.finish(client, task)
        self.connect.side_effect = RuntimeError("private server-project-key notebook-user-key")
        failed, task = self.launch()
        await asyncio.wait_for(task, 2)
        for secret in ["private", "server-project-key", "notebook-user-key"]:
            self.assertNotIn(secret, json.dumps(client.sent + failed.sent))

    async def test_disconnect_cancels_reader_and_closes_upstream(self):
        client, task = self.launch()
        await client.next("session.started")
        client.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertTrue(self.provider.closed)
        self.assertTrue(self.provider.recv_cancelled)
        self.assertEqual(self.provider.sent[-1]["type"], "session.close")

    async def test_route_cancellation_closes_upstream_and_child_tasks(self):
        client, task = self.launch()
        await client.next("session.started")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.provider.closed)
        self.assertTrue(self.provider.recv_cancelled)

    async def test_no_commands_before_started(self):
        self.provider.auto_start = False
        client, task = self.launch()
        client.send({"type": "response.create"})
        await asyncio.wait_for(task, 2)
        self.assertEqual(client.sent[-1]["error"]["code"], "invalid_live_event")
        self.assertFalse(any(event["type"] == "response.create" for event in self.provider.sent))
        self.assertTrue(self.provider.closed)

    async def test_startup_timeout_and_finalization_timeout_cleanup(self):
        self.provider.auto_start = False
        with patch.object(live, "START_TIMEOUT", 0.05):
            client, task = self.launch()
            await asyncio.wait_for(task, 2)
        self.assertTrue(self.provider.closed)
        self.assertEqual(client.sent[-1]["error"]["code"], "live_provider_unavailable")
        self.provider = Provider(auto_close=False)
        self.connect.return_value = self.provider
        with patch.object(live, "CLOSE_TIMEOUT", 0.05):
            client, task = self.launch()
            await client.next("session.started")
            await self.finish(client, task)
        self.assertTrue(self.provider.closed)
        self.assertEqual(client.sent[-1]["error"]["code"], "live_provider_unavailable")

    async def test_provider_eof_is_not_reported_as_final_usage(self):
        client, task = self.launch()
        await client.next("session.started")
        self.provider.emit(RuntimeError("socket ended with private detail"))
        await asyncio.wait_for(task, 2)
        self.assertFalse(any(event["type"] == "session.closed" for event in client.sent))
        self.assertEqual(client.sent[-1]["error"]["code"], "live_provider_unavailable")
        self.assertTrue(self.provider.closed)

    async def test_client_without_start_times_out_before_quota(self):
        with patch.object(live, "START_TIMEOUT", 0.05):
            _, task = self.launch(start=False)
            await asyncio.wait_for(task, 2)
        self.reserve.assert_not_called()
        self.connect.assert_not_called()

    async def test_slow_notebook_does_not_leave_provider_running(self):
        client, task = self.launch()
        await client.next("session.started")
        async def blocked_send(event):
            await asyncio.Event().wait()
        client.send_json = blocked_send
        with patch.object(live, "SEND_TIMEOUT", 0.03):
            self.provider.emit({"type": "session.output_transcript.delta", "delta": "hello"})
            await asyncio.wait_for(task, 2)
        self.assertTrue(self.provider.closed)
        self.assertEqual(self.provider.sent[-1]["type"], "session.close")


if __name__ == "__main__":
    unittest.main()
