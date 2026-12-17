import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import service_host as host


class ServiceHostTests(unittest.TestCase):
    def test_strict_mode_default_and_invalid_values(self):
        self.assertEqual(host.vlm_mode({}), 'local')
        self.assertEqual(host.vlm_mode({'MINDMATE_VLM_MODE': ' worker '}), 'worker')
        for value in ('', 'remote', 'workers', None):
            with self.assertRaises(ValueError): host.vlm_mode({'MINDMATE_VLM_MODE': value})

    def test_worker_cycle_never_starts_or_checks_local_vlm_even_with_token(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'outputs/vlm').mkdir(parents=True)
            (root/'outputs/vlm/token.txt').write_text('test-token-1234567890123456789')
            start, ready = Mock(), Mock(return_value=False)
            with patch.object(host, 'ROOT', root):
                host.service_cycle('worker', start, ready)
                host.service_cycle('worker', start, ready)
        self.assertEqual([call.args[0] for call in start.call_args_list], ['wsl','api','wsl','api'])
        self.assertTrue(all(call.args[0] == 'http://127.0.0.1:8000/health' for call in ready.call_args_list))
        api = start.call_args_list[1].args[1]
        self.assertEqual(api[api.index('--ws-max-size')+1], '1048576')
        self.assertEqual(api[api.index('--workers')+1], '1')

    def test_local_mode_keeps_legacy_vlm_start_and_preload(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'outputs/vlm').mkdir(parents=True)
            (root/'outputs/vlm/token.txt').write_text('test-token-1234567890123456789')
            start, ready = Mock(), Mock(return_value=False)
            with patch.object(host, 'ROOT', root): host.service_cycle('local', start, ready)
        self.assertEqual([call.args[0] for call in start.call_args_list], ['wsl','api','vlm'])
        self.assertIn('--preload', start.call_args_list[-1].args[1])
        self.assertIn('18767', start.call_args_list[-1].args[1])

    def test_healthy_worker_api_keeps_only_wsl_alive(self):
        start, ready = Mock(), Mock(return_value=True)
        host.service_cycle('worker', start, ready)
        self.assertEqual([call.args[0] for call in start.call_args_list], ['wsl'])

    def test_bad_mode_has_no_service_side_effects(self):
        start, ready = Mock(), Mock()
        with self.assertRaises(ValueError): host.service_cycle('invalid', start, ready)
        start.assert_not_called()
        ready.assert_not_called()

    def test_main_rejects_invalid_loaded_configuration_without_launch(self):
        with patch.object(host, 'stop_requested', return_value=False), patch.object(host.os, 'chdir'), \
             patch('dotenv.load_dotenv') as load, patch.dict(os.environ, MINDMATE_VLM_MODE='invalid'), \
             patch.object(host.subprocess, 'Popen') as launch, contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(host.main(), 1)
            load.assert_called_once_with(host.ROOT/'.env', override=True)
            launch.assert_not_called()
            self.assertIn('local or worker', stdout.getvalue())


if __name__ == '__main__': unittest.main()
