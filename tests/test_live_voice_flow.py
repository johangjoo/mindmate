"""Prompt voice create -> owned Live start -> delete, without DB or API calls."""
import asyncio
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server import live_proxy
from server.live_voices import LiveVoiceService, create_router


class LiveVoiceFlowTests(unittest.TestCase):
    def test_created_voice_is_owned_reused_and_revoked_after_delete(self):
        calls = []

        def transport(request):
            calls.append(request)
            self.assertEqual(request.headers["authorization"], "Bearer synthetic-project")
            if request.method == "POST":
                self.assertEqual(json.loads(request.content), {
                    "type": "prompt", "model": "auto", "name": "Test voice",
                    "prompt": "차분한 성인 목소리"})
                return httpx.Response(200, json={"object": "audio.voice", "id": "voice_synthetic",
                    "name": "Test voice", "created_at": 0, "type": "prompt", "prompt": "차분한 성인 목소리"})
            self.assertEqual(request.method, "DELETE")
            self.assertTrue(str(request.url).endswith("/voice_synthetic"))
            return httpx.Response(200, json={"id": "voice_synthetic", "object": "audio.voice.deleted", "deleted": True})

        def auth(user_id: str, x_api_key: str | None = Header(default=None)):
            if x_api_key != "synthetic-" + user_id:
                raise HTTPException(401)

        provider_events = asyncio.Queue()
        sent = []

        async def send(raw):
            event = json.loads(raw)
            sent.append(event)
            kind = "session.started" if event["type"] == "session.start" else "session.closed"
            provider_events.put_nowait(json.dumps({"type": kind}))

        provider = Mock(send=AsyncMock(side_effect=send), recv=provider_events.get, close=AsyncMock())
        request_id = str(uuid4())
        body = {"request_id": request_id, "name": "Test voice", "prompt": "차분한 성인 목소리"}
        start = {"type": "session.start", "session": {
            "instructions": "한국어로 대화합니다.", "audio": {"output": {"voice": {"id": "voice_synthetic"}}}}}
        headers = {"X-API-Key": "synthetic-owner"}
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {
                "OPENAI_API_KEY": "synthetic-project", "MINDMATE_LIVE_ENROLL_USERS": ""}), \
                patch.object(live_proxy, "_connect", AsyncMock(return_value=provider)) as connect, \
                patch.object(live_proxy, "reserve") as reserve:
            service = LiveVoiceService(Path(directory), transport=httpx.MockTransport(transport))
            allowed = Mock()
            app = FastAPI()
            app.include_router(create_router(auth, service=service, authorize_create=allowed))
            app.include_router(live_proxy.create_router(lambda: nullcontext(Mock()), auth, voice_service=service))
            with TestClient(app) as client:
                self.assertEqual(client.post("/users/owner/live/voices", json=body).status_code, 401)
                self.assertEqual(calls, [])
                response = client.post("/users/owner/live/voices", headers=headers, json=body)
                self.assertEqual(response.status_code, 202, response.text)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    state = client.get(f"/users/owner/live/voices/requests/{request_id}", headers=headers).json()
                    if state["status"] != "creating":
                        break
                    time.sleep(0.01)
                self.assertEqual(state["status"], "ready", state)
                self.assertEqual(client.post("/users/owner/live/voices", headers=headers, json=body).status_code, 200)
                self.assertEqual(len(calls), 1)
                listing = client.get("/users/owner/live/voices", headers=headers)
                self.assertIn("no-store", listing.headers["cache-control"])
                self.assertEqual(listing.json()["voices"][0]["voice_id"], "voice_synthetic")
                self.assertEqual(client.get("/users/other/live/voices", headers={"X-API-Key": "synthetic-other"}).json()["voices"], [])
                with client.websocket_connect("/users/other/live/session", headers={"X-API-Key": "synthetic-other"}) as socket:
                    socket.send_json(start)
                    self.assertEqual(socket.receive_json()["error"]["code"], "invalid_live_event")
                reserve.assert_not_called()
                connect.assert_not_called()
                with client.websocket_connect("/users/owner/live/session", headers=headers) as socket:
                    socket.send_json(start)
                    self.assertEqual(socket.receive_json()["type"], "session.started")
                    socket.send_json({"type": "session.close"})
                    self.assertEqual(socket.receive_json()["type"], "session.closed")
                self.assertEqual(sent[0]["session"]["audio"]["output"]["voice"], {"id": "voice_synthetic"})
                self.assertIn("Voice description:\n차분한 성인 목소리", sent[0]["session"]["instructions"])
                self.assertEqual(client.delete("/users/other/live/voices/voice_synthetic", headers={"X-API-Key": "synthetic-other"}).status_code, 404)
                self.assertEqual(len(calls), 1)
                self.assertTrue(client.delete("/users/owner/live/voices/voice_synthetic", headers=headers).json()["deleted"])
                self.assertEqual(len(calls), 2)
                reserve.reset_mock()
                connect.reset_mock()
                with client.websocket_connect("/users/owner/live/session", headers=headers) as socket:
                    socket.send_json(start)
                    self.assertEqual(socket.receive_json()["error"]["code"], "invalid_live_event")
                reserve.assert_not_called()
                connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
