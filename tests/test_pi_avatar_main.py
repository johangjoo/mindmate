"""Entry point lifecycle with all devices and network services mocked."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import main


class AvatarEntryPointTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_pi_with_ui_starts_background_sync_and_always_closes(self):
        for profile, enabled, fail in (("pi", True, False), ("pi", True, True),
                                       ("pi", False, False), ("pc", True, False)):
            ui = Mock(start=AsyncMock(), close=AsyncMock(), port=8766)
            sync = Mock(start=Mock(), close=AsyncMock())
            cfg = SimpleNamespace(profile_name=profile)
            runner = AsyncMock(side_effect=RuntimeError("device unavailable") if fail else None)
            with self.subTest(profile=profile, enabled=enabled, fail=fail), \
                    patch.dict(os.environ, {"MINDMATE_PROFILE": profile, "MINDMATE_UI_ENABLED": str(enabled),
                                            "MINDMATE_PIR_ENABLED": "false"}, clear=True), \
                    patch.object(main, "KioskBridge", return_value=ui), \
                    patch.object(main, "load_config", return_value=cfg), \
                    patch.object(main, "_run", runner), \
                    patch.object(main.asyncio, "sleep", AsyncMock()), \
                    patch("avatar_client.AvatarSync.from_config", return_value=sync) as factory:
                if fail:
                    with self.assertRaises(RuntimeError):
                        await main._main()
                else:
                    await main._main()
                runner.assert_awaited_once_with(cfg, ui)
                ui.close.assert_awaited_once()
                if profile == "pi" and enabled:
                    factory.assert_called_once_with(cfg, ui)
                    sync.start.assert_called_once()
                    sync.close.assert_awaited_once()
                else:
                    factory.assert_not_called()

    async def test_avatar_configuration_failure_does_not_stop_voice_runtime(self):
        ui = Mock(start=AsyncMock(), close=AsyncMock(), port=8766)
        cfg = SimpleNamespace(profile_name="pi")
        runner = AsyncMock()
        with patch.dict(os.environ, {"MINDMATE_PROFILE":"pi", "MINDMATE_UI_ENABLED":"true", "MINDMATE_PIR_ENABLED":"false"}, clear=True), \
                patch.object(main, "KioskBridge", return_value=ui), \
                patch.object(main, "load_config", return_value=cfg), \
                patch.object(main, "_run", runner), \
                patch("avatar_client.AvatarSync.from_config", side_effect=ValueError("missing account")):
            await main._main()
        runner.assert_awaited_once_with(cfg, ui)
        ui.update.assert_any_call(avatar_status="error", avatar_notice="캐릭터 계정 연결 확인 필요")
        ui.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
