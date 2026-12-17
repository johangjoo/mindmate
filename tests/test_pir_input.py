import asyncio
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pir_input import prepare_pir_input, read_pir_level, watch_pir
from ui_bridge import KioskBridge


class PirReadingTests(unittest.TestCase):
    def test_preparation_changes_only_unused_pin(self):
        with patch('pir_input.subprocess.run', return_value=SimpleNamespace(stdout='27: none pd | lo')) as run:
            prepare_pir_input(27)
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [['pinctrl', 'get', '27'], ['pinctrl', 'set', '27', 'ip', 'pd']])
        for raw in ('27: ip pu | hi', '27: ip pd | lo'):
            with patch('pir_input.subprocess.run', return_value=SimpleNamespace(stdout=raw)) as run:
                prepare_pir_input(27)
                self.assertEqual(run.call_count, 1)

    def test_pi5_abbreviated_inactive_mode_requires_the_full_gpio27_report(self):
        raw = '27: no    pd | -- // GPIO27 = none\n'
        with patch('pir_input.subprocess.run', return_value=SimpleNamespace(stdout=raw)) as run:
            prepare_pir_input(27)
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [['pinctrl', 'get', '27'], ['pinctrl', 'set', '27', 'ip', 'pd']])
        for pin, unsafe in [(26, raw.replace('27', '26')), (27, '27: no pd | --'),
                            (27, raw.replace('GPIO27', 'GPIO26')), (27, raw.replace('--', 'hi')),
                            (27, raw.replace('none', 'output')), (27, raw.replace('pd', 'pu')),
                            (27, raw + '27: op dh | hi')]:
            with self.subTest(raw=unsafe), patch('pir_input.subprocess.run', return_value=SimpleNamespace(stdout=unsafe)) as run:
                with self.assertRaises(ValueError):
                    prepare_pir_input(pin)
                self.assertEqual(run.call_count, 1)

    def test_preparation_preserves_output_alternate_and_unknown_pin_modes(self):
        for raw in ('27: op dh | hi', '27: a0 pu | hi', '26: none pd | lo', '', '27: unknown'):
            with self.subTest(raw=raw), patch('pir_input.subprocess.run', return_value=SimpleNamespace(stdout=raw)) as run:
                with self.assertRaises(ValueError):
                    prepare_pir_input(27)
                self.assertEqual(run.call_count, 1)
        with patch('pir_input.subprocess.run') as run:
            for pin in (-1, 28, True, '27'):
                with self.assertRaises(ValueError):
                    prepare_pir_input(pin)
            run.assert_not_called()

    def test_reads_high_low_without_configuring_pin(self):
        with patch('pir_input.subprocess.run') as run:
            for level, expected in (('lo', False), ('hi', True)):
                run.return_value = SimpleNamespace(stdout=f'27: ip    pd | {level} // GPIO27 = input\n')
                self.assertEqual(read_pir_level(27), expected)
                run.assert_called_with(['pinctrl', 'get', '27'], capture_output=True,
                                       text=True, check=True, timeout=1)

    def test_invalid_or_non_input_pin_is_not_treated_as_no_motion(self):
        for raw in ('', '27: op dh | hi // GPIO27 = output', '26: ip pd | lo',
                    '27: a0 pu | hi // alternative function'):
            with patch('pir_input.subprocess.run', return_value=SimpleNamespace(stdout=raw)):
                with self.assertRaises(ValueError):
                    read_pir_level(27)
        with patch('pir_input.subprocess.run') as run:
            for pin in (-1, 28, True, '27'):
                with self.assertRaises(ValueError):
                    read_pir_level(pin)
            run.assert_not_called()


class PirMonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_setup_requires_explicit_pi_opt_in(self):
        for profile, setting, expected in [('pc', 'true', 0), ('pi', '', 0), ('pi', 'false', 0), ('pi', 'true', 1)]:
            with self.subTest(profile=profile, setting=setting), \
                    patch.dict(os.environ, {'MINDMATE_PROFILE': profile, 'MINDMATE_PIR_CONFIGURE_INPUT': setting}), \
                    patch('pir_input.prepare_pir_input') as prepare:
                ui = KioskBridge()
                task = asyncio.create_task(watch_pir(ui, reader=Mock(return_value=False), interval=.01))
                try:
                    async with asyncio.timeout(2):
                        while ui.state['pir'] != 'clear':
                            await asyncio.sleep(.01)
                    self.assertEqual(prepare.call_count, expected)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_failed_setup_is_not_retried_and_reads_can_recover(self):
        with patch.dict(os.environ, {'MINDMATE_PROFILE': 'pi', 'MINDMATE_PIR_CONFIGURE_INPUT': 'true'}), \
                patch('pir_input.prepare_pir_input', side_effect=OSError('setup unavailable')) as prepare:
            ui = KioskBridge()
            reader = Mock(return_value=True)
            task = asyncio.create_task(watch_pir(ui, reader=reader, interval=.01))
            try:
                async with asyncio.timeout(2):
                    while ui.state['pir'] != 'error':
                        await asyncio.sleep(.01)
                self.assertIn('입력 설정 실패', ui.state['pir_notice'])
                async with asyncio.timeout(2):
                    while reader.call_count < 2:
                        await asyncio.sleep(.01)
                self.assertEqual(ui.state['pir'], 'motion')
                self.assertEqual(ui.state['pir_notice'], '')
                prepare.assert_called_once_with(27)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_real_bridge_reports_changes_recovers_and_cleans_up(self):
        ui = KioskBridge()
        ui.update(mode='idle', gesture='ready', gesture_test=True)
        observed = []
        update = ui.update

        def record(**changes):
            observed.append(changes.get('pir'))
            update(**changes)

        ui.update = record
        reader = Mock(side_effect=[False, True, subprocess.TimeoutExpired('pinctrl', 1), False, False])
        with patch.dict(os.environ, {'MINDMATE_PIR_CONFIGURE_INPUT': 'false'}):
            task = asyncio.create_task(watch_pir(ui, reader=reader, interval=.01))
            # Let startup inspect the explicit read-only setting before restoring
            # the outer environment; no real GPIO command is used in this test.
            await asyncio.sleep(0)
        try:
            async with asyncio.timeout(3):
                while observed.count('clear') < 2:
                    await asyncio.sleep(.01)
            self.assertEqual(observed[:5], ['starting', 'clear', 'motion', 'error', 'clear'])
            self.assertEqual(ui.state['mode'], 'idle')
            self.assertEqual(ui.state['gesture'], 'ready')
            self.assertTrue(ui.state['gesture_test'])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(ui.state['pir'], 'off')


if __name__ == '__main__':
    unittest.main()
