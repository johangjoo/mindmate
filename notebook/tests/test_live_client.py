"""Offline protocol/security tests. No listening sockets, services or model calls."""
import asyncio
import base64
import json
import unittest
from unittest.mock import AsyncMock, patch

from src import live_client as live


def options(**changes):
    fields = dict(base_url="https://relay.example", user_id="synthetic-user", api_key="test-secret",
                  instructions="voice instructions", backend_instructions="backend instructions")
    fields.update(changes)
    return live.LiveClientOptions(**fields)


class FakeSocket:
    def __init__(self, *, auto_start=True, auto_close=True):
        self.auto_start, self.auto_close = auto_start, auto_close
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        self.send_gate = None
        self.send_entered = asyncio.Event()
        self.on_close = []

    async def send(self, raw):
        event = json.loads(raw)
        self.send_entered.set()
        if self.send_gate is not None:
            await self.send_gate.wait()
        self.sent.append(event)
        if event["type"] == "session.start" and self.auto_start:
            self.feed({"type": "session.started", "session": {"id": "session-synthetic"}})
        if event["type"] == "session.close" and self.auto_close:
            for item in self.on_close:
                self.feed(item)
            self.feed({"type": "session.closed", "session": {"id": "session-synthetic"}})

    def feed(self, event):
        self.incoming.put_nowait(json.dumps(event) if isinstance(event, dict) else event)

    def __aiter__(self):
        return self

    async def __anext__(self):
        value = await self.incoming.get()
        if value is None:
            raise StopAsyncIteration
        if isinstance(value, Exception):
            raise value
        return value

    async def close(self):
        self.closed = True
        self.incoming.put_nowait(None)


class LiveURLTests(unittest.TestCase):
    def test_tls_path_quotes_user_id(self):
        self.assertEqual(live.relay_url("https://relay.example/prefix/", "a/b 한"),
                         "wss://relay.example/prefix/users/a%2Fb%20%ED%95%9C/live/session")

    def test_plaintext_only_loopback(self):
        for host in ("localhost", "127.0.0.1", "[::1]"):
            with self.subTest(host=host):
                self.assertTrue(live.relay_url(f"http://{host}:8000", "u").startswith("ws://"))
        for origin in ("http://relay.example", "ws://192.0.2.1", "ftp://localhost",
                       "https://u:p@relay.example", "https://relay.example?", "https://relay.example#",
                       "https://relay.example:bad", "https://relay.example\n", "https://relay.example\\x",
                       "https:///path", "http://localhost.evil.example"):
            with self.subTest(origin=origin), self.assertRaisesRegex(live.LiveClientError, "invalid_relay_url"):
                live.relay_url(origin, "u")

    def test_reject_dot_user_and_unsafe_auth(self):
        for user in ("", ".", "..", "u\n", None):
            with self.subTest(user=user), self.assertRaises(live.LiveClientError):
                live.LiveClient(options(user_id=user))
        for key in ("", "key\r\nX-Header: y", "with space", "한글"):
            with self.subTest(key=key), self.assertRaisesRegex(live.LiveClientError, "invalid_options"):
                live.LiveClient(options(api_key=key))

    def test_options_do_not_repr_credentials_or_prompts(self):
        shown = repr(options())
        for hidden in ("test-secret", "synthetic-user", "relay.example", "voice instructions", "backend instructions"):
            self.assertNotIn(hidden, shown)

    def test_voice_is_limited_to_server_allowlist(self):
        for voice in ("other", None, [], True):
            with self.subTest(voice=voice), self.assertRaisesRegex(live.LiveClientError, "invalid_options"):
                live.LiveClient(options(voice=voice))
        self.assertEqual(live.LiveClient(options(voice="marin"))._options.voice, "marin")

    def test_all_live_builtin_voices_and_prompt_id_shape(self):
        self.assertEqual(len(live.LIVE_BUILTIN_VOICES), 38)
        for voice in live.LIVE_BUILTIN_VOICES:
            with self.subTest(voice=voice):
                self.assertEqual(live.LiveClient(options(voice=voice))._voice, voice)
        for invalid in ({}, {"id": ""}, {"id": " "}, {"id": "id\nsecret"},
                        {"id": "voice_"}, {"id": "voice_한글"}, {"id": "voice_x/y"},
                        {"id": "voice_" + "x" * 241}, {"id": True}, {"id": "v", "prompt": "hidden"},
                        {"id": "v", "extra": 1}):
            with self.subTest(value=invalid), self.assertRaisesRegex(live.LiveClientError, "invalid_options"):
                live.LiveClient(options(voice=invalid))
        for identifier in ("voice_a", "voice_Ab1_-", "voice_" + "x" * 240):
            with self.subTest(identifier=identifier):
                self.assertEqual(live.LiveClient(options(voice={"id": identifier}))._voice, {"id": identifier})

    def test_redirect_never_returns_location(self):
        connector = live.NoRedirectConnect("wss://relay.example", proxy=None)
        error = connector.process_redirect(RuntimeError("https://evil.example/test-secret"))
        self.assertIsInstance(error, live.LiveClientError)
        self.assertEqual(str(error), "redirect_rejected")


class LiveClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.socket = FakeSocket()
        self.connector = AsyncMock(return_value=self.socket)
        self.patcher = patch.object(live, "NoRedirectConnect", self.connector)
        self.patcher.start()
        self.client = live.LiveClient(options())

    async def asyncTearDown(self):
        with patch.object(live, "CLOSE_TIMEOUT", .03):
            await self.client.close()
        self.patcher.stop()

    async def test_explicit_low_remains_compatible(self):
        self.client = live.LiveClient(options(reasoning_effort="low"))
        await self.client.connect()
        backend = self.socket.sent[0]["session"]["delegation"]["responses"]
        self.assertEqual(backend["reasoning"], {"effort": "low"})
        with self.assertRaises(live.LiveClientError):
            live.LiveClient(options(reasoning_effort="high"))

    async def test_start_exact_pinned_contract_no_tools_and_safe_transport(self):
        await self.client.connect()
        start = self.socket.sent[0]
        self.assertEqual(start["type"], "session.start")
        self.assertEqual(set(start), {"type", "event_id", "session"})
        self.assertEqual(start["session"], {
            "model": "gpt-live-1.1", "instructions": "voice instructions", "store": False,
            "audio": {"format": {"type": "audio/pcm", "rate": 24000}, "output": {"voice": "noeul"}},
            "delegation": {"type": "responses", "responses": {"model": "gpt-6-luna",
                "reasoning": {"effort": "medium"}, "instructions": "backend instructions"}},
        })
        self.assertNotIn("tools", json.dumps(start))
        args, kwargs = self.connector.call_args
        self.assertEqual(args[0], "wss://relay.example/users/synthetic-user/live/session")
        self.assertEqual(kwargs["additional_headers"], {"X-API-Key": "test-secret"})
        self.assertIsNone(kwargs["proxy"])
        self.assertIsNone(kwargs["compression"])
        self.assertEqual(kwargs["max_size"], live.MAX_FRAME_BYTES)
        self.assertTrue(kwargs["logger"].disabled)
        self.assertEqual(self.client.session_id, "session-synthetic")

    async def test_audio_waits_for_start_ack(self):
        self.socket.auto_start = False
        connecting = asyncio.create_task(self.client.connect())
        await self.socket.send_entered.wait()
        self.assertFalse(connecting.done())
        with self.assertRaisesRegex(live.LiveClientError, "session_not_ready"):
            await self.client.send_input_audio(b"\x00\x01")
        self.socket.feed({"type": "session.started", "session": {"id": "session-synthetic"}})
        await connecting
        pcm = b"\x00\x01\x02\x03"
        await self.client.send_input_audio(pcm)
        self.assertEqual(self.socket.sent[-1], {"type": "session.input_audio.append",
                                                "audio": base64.b64encode(pcm).decode("ascii")})

    async def test_prompt_voice_sends_only_frozen_id_without_prompt_or_tools(self):
        chosen = {"id": "voice_synthetic"}
        self.client = live.LiveClient(options(voice=chosen))
        chosen["id"] = "voice_changed_after_construction"
        await self.client.connect()
        session = self.socket.sent[0]["session"]
        self.assertEqual(session["audio"]["output"]["voice"], {"id": "voice_synthetic"})
        self.assertEqual(set(session["audio"]["output"]), {"voice"})
        self.assertNotIn("prompt", session)
        self.assertNotIn("tools", session["delegation"]["responses"])
        self.assertEqual(session["model"], "gpt-live-1.1")

    async def test_invalid_audio_is_not_sent(self):
        await self.client.connect()
        for pcm in (b"", b"x", "abc", b"\0" * (live.MAX_AUDIO_BYTES + 2)):
            with self.subTest(size=len(pcm)), self.assertRaisesRegex(live.LiveClientError, "invalid_audio"):
                await self.client.send_input_audio(pcm)
        self.assertEqual(len(self.socket.sent), 1)

    async def test_tool_result_and_continuation_payload_preserved(self):
        await self.client.connect()
        output = {"type": "response.item.create", "event_id": "synthetic-tool",
                  "item": {"type": "function_call_output", "call_id": "call-synthetic", "output": '{"ok":true}'}}
        continuation = {"type": "response.create"}
        await self.client.send_event(output)
        await self.client.send_event(continuation)
        self.assertEqual(self.socket.sent[-2:], [output, continuation])

    async def test_update_only_backend_instructions(self):
        await self.client.connect()
        allowed = {"type": "session.update", "session": {"delegation": {
            "responses": {"instructions": "updated"}}}}
        await self.client.send_event(allowed)
        self.assertEqual(self.socket.sent[-1], allowed)
        for forbidden in (
            {"type": "session.update", "session": {"instructions": "frontend"}},
            {"type": "session.update", "session": {"delegation": {"responses": {"tools": []}}}},
            {"type": "response.create", "response": {"model": "other"}},
            {"type": "response.cancel"}, {"type": "session.response.cancel"},
            {"type": "session.close"}, {"type": "session.start"},
            {"type": "session.instructions.append", "text": "stop"},
        ):
            with self.subTest(event=forbidden), self.assertRaisesRegex(live.LiveClientError, "invalid_client_event"):
                await self.client.send_event(forbidden)

    async def test_invalid_tool_json_duplicate_nonfinite_and_oversize(self):
        await self.client.connect()
        for output in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":1e999}', 'not json'):
            with self.subTest(output=output), self.assertRaisesRegex(live.LiveClientError, "invalid_client_event"):
                await self.client.send_event({"type": "response.item.create", "item": {
                    "type": "function_call_output", "call_id": "c", "output": output}})
        with patch.object(live, "MAX_FRAME_BYTES", 64), self.assertRaises(live.LiveClientError):
            await self.client.send_event({"type": "session.update", "session": {"delegation": {
                "responses": {"instructions": "x" * 100}}}})

    async def test_close_and_receiver_drain_last_transcript_in_order(self):
        await self.client.connect()
        seen = []
        async def handler(event):
            await asyncio.sleep(0)
            seen.append(event)
        receiver = asyncio.create_task(self.client.receive_events(handler))
        last = {"type": "session.input_transcript.delta", "delta": " synthetic last words "}
        self.socket.on_close = [last]
        confirmed = await self.client.close()
        await asyncio.wait_for(receiver, .5)
        self.assertTrue(confirmed)
        self.assertTrue(self.client.close_confirmed)
        self.assertEqual([e["type"] for e in seen], ["session.started", last["type"], "session.closed"])
        self.assertEqual(seen[1], last)
        self.assertTrue(self.socket.closed)

    async def test_interrupt_is_one_idempotent_close_no_response_cancel(self):
        await self.client.connect()
        self.assertEqual(await asyncio.gather(self.client.interrupt(), self.client.close(), self.client.close()),
                         [True, True, True])
        self.assertEqual([e["type"] for e in self.socket.sent], ["session.start", "session.close"])
        with self.assertRaisesRegex(live.LiveClientError, "session_not_ready"):
            await self.client.send_input_audio(b"\0\0")
        with self.assertRaisesRegex(live.LiveClientError, "client_already_used"):
            await self.client.connect()
        self.connector.assert_awaited_once()

    async def test_close_timeout_returns_unconfirmed_without_reconnect(self):
        self.socket.auto_close = False
        await self.client.connect()
        with patch.object(live, "CLOSE_TIMEOUT", .02):
            self.assertFalse(await self.client.close())
        self.assertEqual(self.client.error_code, "close_timeout")
        self.assertTrue(self.socket.closed)
        with self.assertRaisesRegex(live.LiveClientError, "close_timeout"):
            await self.client.receive_events(AsyncMock())
        self.connector.assert_awaited_once()

    async def test_start_timeout_closes_transport_no_retry(self):
        self.socket.auto_start = False
        with patch.object(live, "START_TIMEOUT", .02), self.assertRaisesRegex(live.LiveClientError, "start_timeout"):
            await self.client.connect()
        self.assertTrue(self.socket.closed)
        self.connector.assert_awaited_once()

    async def test_close_during_start_ack_wait(self):
        self.socket.auto_start = False
        connecting = asyncio.create_task(self.client.connect())
        await self.socket.send_entered.wait()
        self.assertFalse(await self.client.close())
        with self.assertRaisesRegex(live.LiveClientError, "closing"):
            await connecting
        self.assertTrue(self.socket.closed)
        self.assertNotIn("session.input_audio.append", [e["type"] for e in self.socket.sent])

    async def test_close_during_socket_open_cancels_only_open(self):
        started = asyncio.Event()
        async def blocked(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()
        self.connector.side_effect = blocked
        connecting = asyncio.create_task(self.client.connect())
        await started.wait()
        self.assertFalse(await self.client.close())
        with self.assertRaisesRegex(live.LiveClientError, "closing"):
            await connecting

    async def test_cancel_connect_cleans_socket(self):
        self.socket.auto_start = False
        connecting = asyncio.create_task(self.client.connect())
        await self.socket.send_entered.wait()
        connecting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await connecting
        self.assertTrue(self.socket.closed)

    async def test_remote_error_at_start_is_sanitized(self):
        self.socket.auto_start = False
        connecting = asyncio.create_task(self.client.connect())
        await self.socket.send_entered.wait()
        self.socket.feed({"type": "error", "error": {"message": "test-secret https://private.example"}})
        with self.assertRaisesRegex(live.LiveClientError, "^start_rejected$"):
            await connecting
        self.assertTrue(self.socket.closed)

    async def test_transport_exception_sanitized_without_automatic_retry(self):
        self.connector.side_effect = RuntimeError("test-secret https://private.example")
        with self.assertRaisesRegex(live.LiveClientError, "^connection_failed$"):
            await self.client.connect()
        self.connector.assert_awaited_once()

    async def test_disconnect_drains_then_errors_without_reconnect(self):
        await self.client.connect()
        sample = {"type": "session.input_transcript.delta", "delta": "unchanged synthetic text"}
        self.socket.feed(sample)
        self.socket.feed(None)
        seen = []
        async def handler(event):
            seen.append(event)
        with self.assertRaisesRegex(live.LiveClientError, "connection_closed"):
            await self.client.receive_events(handler)
        self.assertIn(sample, seen)
        self.assertFalse(await self.client.close())
        self.connector.assert_awaited_once()

    async def test_malformed_incoming_frames_fail_closed(self):
        for raw in ('{"type":"x","type":"y"}', '{"type":"x","n":NaN}',
                    '{"type":"x","n":1e999}', '[]', b'{"type":"x"}'):
            with self.subTest(raw=raw), self.assertRaisesRegex(live.LiveClientError, "invalid_server_event"):
                live._decode(raw)
        with patch.object(live, "MAX_FRAME_BYTES", 5), self.assertRaises(live.LiveClientError):
            live._decode('{"type":"x"}')
        await self.client.connect()
        self.socket.feed('{"type":"x","type":"y"}')
        with self.assertRaisesRegex(live.LiveClientError, "invalid_server_event"):
            await self.client.receive_events(AsyncMock())

    async def test_bounded_queue_reports_overflow(self):
        await self.client.connect()
        for _ in range(live.MAX_QUEUED_EVENTS + 1):
            self.socket.feed({"type": "session.output_audio.delta", "delta": "AAAA"})
        await asyncio.wait_for(self.client._reader_done.wait(), .5)
        self.assertLessEqual(self.client._events.qsize(), live.MAX_QUEUED_EVENTS)
        self.assertEqual(self.client.error_code, "event_queue_full")
        self.assertFalse(await self.client.close())

    async def test_new_application_send_waiting_lock_rechecks_closing(self):
        await self.client.connect()
        await self.client._send_lock.acquire()
        sending = asyncio.create_task(self.client.send_event({"type": "response.create"}))
        await asyncio.sleep(0)
        closing = asyncio.create_task(self.client.close())
        await asyncio.sleep(0)
        self.client._send_lock.release()
        with self.assertRaisesRegex(live.LiveClientError, "session_not_ready"):
            await sending
        self.assertTrue(await closing)
        self.assertEqual([e["type"] for e in self.socket.sent], ["session.start", "session.close"])

    async def test_second_receiver_is_rejected(self):
        await self.client.connect()
        entered = asyncio.Event()
        gate = asyncio.Event()
        async def blocked(event):
            entered.set()
            await gate.wait()
        receiver = asyncio.create_task(self.client.receive_events(blocked))
        await entered.wait()
        with self.assertRaisesRegex(live.LiveClientError, "receiver_already_running"):
            await self.client.receive_events(AsyncMock())
        gate.set()
        await self.client.close()
        await receiver

    async def test_close_before_connect_prevents_later_paid_start(self):
        self.assertFalse(await self.client.close())
        with self.assertRaisesRegex(live.LiveClientError, "client_already_used"):
            await self.client.connect()
        self.connector.assert_not_called()


if __name__ == "__main__":
    unittest.main()
