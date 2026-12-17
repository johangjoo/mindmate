"""No display access: verify boot delay and Pi 5 connector changes."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from raspberry_pi.kiosk import prepare_display


class DisplaySetupTests(unittest.TestCase):
    def test_waits_for_panel_and_uses_the_connected_dsi_port(self):
        calls = []
        def run(command, **kwargs):
            calls.append(command)
            if command == ['wlr-randr']:
                text = '' if len(calls) == 1 else 'DSI-1 "Touch Display"\n  Enabled: yes\n'
                return SimpleNamespace(stdout=text, returncode=0)
            return SimpleNamespace(returncode=0)
        with patch.object(prepare_display, 'dotenv_values', return_value={
                'MINDMATE_DISPLAY_OUTPUT': 'DSI-2', 'MINDMATE_DISPLAY_TRANSFORM': '90'}), \
             patch.object(prepare_display.shutil, 'which', return_value='/usr/bin/wlr-randr'), \
             patch.object(prepare_display.subprocess, 'run', side_effect=run), \
             patch.object(prepare_display.time, 'sleep'):
            prepare_display.main()
        self.assertEqual(calls[-1], ['wlr-randr', '--output', 'DSI-1', '--transform', '90'])

    def test_headless_output_is_never_rotated(self):
        with patch.object(prepare_display, 'dotenv_values', return_value={'MINDMATE_DISPLAY_OUTPUT': 'DSI-2'}), \
             patch.object(prepare_display.shutil, 'which', return_value='/usr/bin/wlr-randr'), \
             patch.object(prepare_display.subprocess, 'run', return_value=SimpleNamespace(stdout='NOOP-1 "Headless"', returncode=0)) as run, \
             patch.object(prepare_display.time, 'sleep'):
            prepare_display.main()
        self.assertEqual(run.call_count, 6)
        self.assertTrue(all(c.args[0] == ['wlr-randr'] for c in run.call_args_list))
