"""Verify Pi wake events independently of conversation and PIR updates."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from websockets.asyncio.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ui_bridge import KioskBridge, wait_for_wake


class RobotIndicators(unittest.IsolatedAsyncioTestCase):
    async def test_repeated_detection_over_websocket(self):
        bridge = KioskBridge(pi_mode=True)
        bridge.update(mode="idle", pir="clear")
        await bridge.start(0)
        self.addAsyncCleanup(bridge.close)
        detector = SimpleNamespace(wait_for_wake_phrase=AsyncMock(return_value="test-phrase"))
        host = f"127.0.0.1:{bridge.port}"
        async with connect(f"ws://{host}/ws", origin=f"http://{host}") as ws:
            async def state():
                message = await asyncio.wait_for(ws.recv(), 2)
                self.assertNotIn("test-phrase", message)
                return json.loads(message)

            self.assertEqual((await state())["wake_seq"], 0)
            for sequence in (1, 2):
                self.assertEqual(await wait_for_wake(detector, bridge), "test-phrase")
                self.assertEqual((await state())["wake_seq"], sequence)
            bridge.update(pir="motion")
            motion = await state()
            self.assertEqual((motion["pir"], motion["wake_seq"]), ("motion", 2))

    async def test_automatic_offer_does_not_signal_wake(self):
        bridge = KioskBridge(pi_mode=True)
        detector = SimpleNamespace(wait_for_wake_phrase=asyncio.Event().wait)
        proactive = SimpleNamespace(camera=SimpleNamespace(display_state=lambda: "ready"),
                                    take_offer=object)
        self.assertEqual(await wait_for_wake(detector, bridge, proactive=proactive), "__proactive__")
        self.assertEqual(bridge.state["wake_seq"], 0)

    async def test_desktop_state_is_unchanged(self):
        bridge = KioskBridge()
        detector = SimpleNamespace(wait_for_wake_phrase=AsyncMock(return_value="test-phrase"))
        await wait_for_wake(detector, bridge)
        self.assertNotIn("wake_seq", bridge.state)
