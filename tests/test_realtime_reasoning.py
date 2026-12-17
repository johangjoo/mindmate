"""Exercise Realtime setup and follow-up turns without opening a socket."""
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from src.realtime_client import RealtimeClient, RealtimeClientOptions
from src.tools import TOOL_DEFINITIONS

with patch("dotenv.load_dotenv", return_value=False):
    from src.config import load_config


class RealtimeReasoningTests(unittest.IsolatedAsyncioTestCase):
    async def events(self, modality, **overrides):
        options = RealtimeClientOptions(
            api_key="test", model="gpt-realtime-2.1", voice="marin", language="ko",
            transcription_prompt="", instructions="test", barge_in_enabled=False,
            tools=tuple(TOOL_DEFINITIONS), output_modality=modality, **overrides,
        )
        socket = AsyncMock()
        client = RealtimeClient(options)
        with patch("src.realtime_client.websockets.connect", AsyncMock(return_value=socket)):
            await client.connect()
            await client.create_response(document_input=[{"type": "message"}])
            await client.create_response()
            await client.close()
        return [json.loads(call.args[0]) for call in socket.send.await_args_list]

    async def test_default_effort_and_public_search_survive_document_turn(self):
        for modality in ("audio", "text"):
            with self.subTest(modality=modality):
                update, document, follow_up = await self.events(modality)
                self.assertEqual(update["type"], "session.update")
                session = update["session"]
                self.assertEqual(session["reasoning"], {"effort": "medium"})
                self.assertEqual(session["tool_choice"], "auto")
                self.assertEqual([t["type"] for t in session["tools"] if t["name"] == "search_web"],
                                 ["function"])
                self.assertEqual(document["response"]["tool_choice"], "none")
                self.assertEqual(follow_up["type"], "response.create")
                self.assertEqual(follow_up["response"], {"output_modalities": [modality]})

    async def test_pc_and_pi_defaults_and_explicit_overrides(self):
        for profile in ("pc", "pi"):
            for raw, expected in ((None, "medium"), (" low ", "low"), ("high", "high"), ("", "")):
                env = {"OPENAI_API_KEY": "test", "MINDMATE_PROFILE": profile}
                if raw is not None:
                    env["OPENAI_REALTIME_REASONING_EFFORT"] = raw
                with self.subTest(profile=profile, raw=raw), patch.dict(os.environ, env, clear=True):
                    config = load_config()
                    self.assertEqual(config.reasoning_effort, expected)
                    update, *_ = await self.events(
                        "text" if profile == "pi" else "audio", reasoning_effort=config.reasoning_effort)
                    if expected:
                        self.assertEqual(update["session"]["reasoning"], {"effort": expected})
                    else:
                        self.assertNotIn("reasoning", update["session"])
