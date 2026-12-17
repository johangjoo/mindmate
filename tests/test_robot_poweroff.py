"""All power requests are simulated, including those sent over the real loopback WS."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ui_bridge

REQUEST = dict(type="robot_poweroff", confirm="poweroff")


class PowerCommand(unittest.TestCase):
    @patch("ui_bridge.subprocess.run")
    def test_host_permission_timeout(self, run):
        with patch.object(Path, "read_bytes", return_value=b"other"):
            self.assertFalse(ui_bridge._poweroff_pi())
        run.assert_not_called()
        with patch.object(Path, "read_bytes", return_value=b"Raspberry Pi 5 Model B\0"):
            run.return_value.returncode = 1
            self.assertFalse(ui_bridge._poweroff_pi())
            run.return_value.returncode = 0
            self.assertTrue(ui_bridge._poweroff_pi())
            self.assertEqual(run.call_args.args[0], ["/usr/bin/sudo", "-n", "/usr/bin/systemctl", "poweroff"])
            run.side_effect = subprocess.TimeoutExpired("test", 6)
            self.assertFalse(ui_bridge._poweroff_pi())


class PowerRequest(unittest.IsolatedAsyncioTestCase):
    async def test_request_over_ws(self):
        bridge = ui_bridge.KioskBridge(pi_mode=True)
        await bridge.start(0)
        self.addAsyncCleanup(bridge.close)
        origin = f"http://127.0.0.1:{bridge.port}"
        url = f"ws://127.0.0.1:{bridge.port}/ws"
        with patch.object(ui_bridge, "_poweroff_pi", side_effect=[False, True]) as called:
            with self.assertRaises(InvalidStatus):
                async with connect(url, origin="https://example.org"):
                    self.fail("external origin accepted")
            async with connect(url, origin=origin) as ws:
                await ws.recv()
                for message, expected in [
                    ({"type":"robot_poweroff"},False),
                    (dict(REQUEST, command="unexpected"),False),
                    (REQUEST,False), (REQUEST,True), (REQUEST,False),
                ]:
                    await ws.send(json.dumps(message))
                    self.assertEqual(json.loads(await ws.recv()),dict(type="robot_poweroff_result",ok=expected))
            self.assertEqual(called.call_count, 2)

    async def test_not_in_pc_mode(self):
        with patch.object(ui_bridge, "_poweroff_pi") as called:
            self.assertFalse(await ui_bridge.KioskBridge()._request_poweroff(REQUEST))
            called.assert_not_called()
