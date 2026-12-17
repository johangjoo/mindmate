"""Check the robot entry point without connecting to hardware or remote services."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import main


def pack(use_memory):
    return {
        "text": "private-history",
        "user": {
            "user_name": "테스트", "robot_name": "구름", "persona": "간결하게 답한다.",
            "location": "private-location",
            "document_search": {
                "preset_id": "preset-1", "use_memory": use_memory,
                "documents": [{"name": "sample.pdf", "pages": 4}],
            },
        },
    }


class RobotRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def start_session(self, contexts, *, automatic=False, profile="pi", native=False):
        ui = SimpleNamespace(character_id="study", state={"memory_enabled": False},
                             take_character_request=lambda: None)
        ui.update = ui.state.update
        cfg = SimpleNamespace(
            profile_name=profile, profile_path="test", output_mode="cosyvoice_tts",
            memory_server_url="https://example.invalid", memory_user_id="test", memory_api_key="test",
            tts_barge_in_enabled=False, tts_max_chars=180, api_key="test", model="test",
            transcribe_model="test", reasoning_effort="low",
            profile=SimpleNamespace(
                aec_enabled=False, barge_in_enabled=False, wake_engine="sherpa",
                wake_phrases=("구름아",), voice="marin", instructions="fallback",
                vad_threshold=.75, vad_prefix_padding_ms=300, vad_silence_duration_ms=500,
                sample_rate=24000, chunk_ms=40, input_device="default", output_device="default",
                awake_idle_seconds=30),
        )
        tts = SimpleNamespace(tts_model="qwen-1.7b", verify=AsyncMock())
        tts.with_account_voice = AsyncMock(return_value="marin" if native else tts)
        self.memory = SimpleNamespace(enabled=True, verify=AsyncMock(return_value=True),
                                      get_memory_pack=AsyncMock(side_effect=contexts), save_session=AsyncMock())
        self.notification = object()
        self.runtime = SimpleNamespace(start=Mock(), close=AsyncMock(), speak=True, pending=self.notification)
        pi_runtime = SimpleNamespace(PiProactiveRuntime=Mock(from_env=Mock(return_value=self.runtime)))
        # Even ordinary wake calls have an active PIR/camera runtime on the robot.
        pi = profile == "pi"
        phrases = ["구름아"] * len(contexts)
        if automatic:
            phrases[0] = "__proactive__"
        with (
            patch.dict(os.environ, {"MINDMATE_PROACTIVE_ENABLED": str(pi)}, clear=True),
            patch.dict(sys.modules, {"proactive.pi_runtime": pi_runtime}),
            patch.object(main, "MemoryServerClient", return_value=self.memory),
            patch.object(main, "set_memory_server_config"),
            patch.object(main, "set_default_location"),
            patch.object(main.CosyVoiceTTSClient, "from_config", return_value=tts),
            patch.object(main, "create_wakeword_detector", return_value=SimpleNamespace(close=Mock())) as wake,
            patch.object(main, "wait_for_wake", side_effect=phrases),
            patch.object(main, "write_realtime_prompt_log", return_value=None),
            patch.object(main, "RealtimeClient") as realtime,
            patch.object(main, "SoundDeviceAudioIO"),
            patch.object(main.GestureInput, "from_env"),
            patch.object(main, "run_console_session", return_value=("exit", [], None, None)) as session,
            patch("builtins.print"),
        ):
            await main._run(cfg, ui)
        wake.assert_called_once_with(cfg, prefer_name=pi)
        session.assert_awaited_once()
        self.session = session.await_args.kwargs
        self.options = realtime.call_args.args[0]
        self.tools = {tool["name"] for tool in self.options.tools}

    async def test_document_only_wake_uses_pdf_without_personal_information(self):
        context = pack(False)
        await self.start_session([context])
        self.assertIn("search_documents", self.tools)
        self.assertNotIn("recall_memory", self.tools)
        self.assertNotIn("list_tasks", self.tools)
        self.assertIn("sample.pdf", self.options.instructions)
        self.assertIn("구름", self.options.instructions)
        self.assertNotIn("private-", self.options.instructions)
        self.assertIs(self.session["document_scope"], context["user"]["document_search"])
        self.assertIsNone(self.session["proactive"])
        self.assertEqual(self.options.vad_prefix_padding_ms, 500)
        self.assertTrue(self.session["ease_qwen_ending"])
        self.assertEqual(self.options.reasoning_effort, "low")

    async def test_document_only_skips_automatic_offer_then_refreshes_scope_on_wake(self):
        await self.start_session([pack(False), {"text": "normal-history"}], automatic=True)
        self.assertEqual(self.memory.get_memory_pack.await_count, 2)
        self.assertIsNone(self.session["notification"])
        self.assertIsNone(self.session["document_scope"])
        self.assertNotIn("search_documents", self.tools)
        self.assertIn("search_web", self.tools)
        self.assertIn("normal-history", self.options.instructions)

    async def test_mixed_scope_keeps_alarm_and_native_voice(self):
        await self.start_session([pack(True)], automatic=True, native=True)
        self.assertTrue({"list_tasks", "recall_memory", "search_documents"} <= self.tools)
        self.assertIn("private-history", self.options.instructions)
        self.assertIs(self.session["notification"], self.notification)
        self.assertIs(self.session["proactive"], self.runtime)
        self.assertFalse(self.session["ease_qwen_ending"])
        self.assertEqual(self.options.output_modality, "audio")

    async def test_invalid_scope_does_not_fall_back_to_private_tools(self):
        await self.start_session([pack("false"), pack(False)])
        self.assertEqual(self.memory.get_memory_pack.await_count, 2)
        self.assertNotIn("recall_memory", self.tools)

    async def test_existing_pc_entry_point_preserves_its_defaults(self):
        await self.start_session([{"text": "normal-history"}], profile="pc")
        self.assertEqual(self.options.vad_prefix_padding_ms, 300)
        self.assertFalse(self.session["ease_qwen_ending"])
        self.assertIsNone(self.session["document_scope"])
        self.assertIn("list_tasks", self.tools)
        self.assertIn("search_web", self.tools)
