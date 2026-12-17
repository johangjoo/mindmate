from contextlib import nullcontext
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manage_local as manager


class FakeProcess:
    def __init__(self, pid=10, created=123.5, argv=None, children=(), executable=None):
        self.pid, self.created = pid, created
        self.argv = argv if argv is not None else manager.command('baseline')
        self.executable = executable if executable is not None else self.argv[0]
        self.descendants, self.terminated = list(children), False
    def cmdline(self):
        return self.argv
    def create_time(self):
        return self.created
    def exe(self):
        return self.executable
    def children(self, recursive=True):
        return self.descendants
    def terminate(self):
        self.terminated = True


def listener(pid, ip='127.0.0.1'):
    return types.SimpleNamespace(pid=pid, laddr=types.SimpleNamespace(ip=ip, port=18770))


class ManagerTests(unittest.TestCase):
    def test_pid_reuse_and_command_change_are_rejected(self):
        process = FakeProcess()
        saved = manager.identity(process)
        self.assertEqual(manager.verify_identity(process, saved), saved)
        for bad in (FakeProcess(created=124), FakeProcess(argv=['python.exe', 'another.py'])):
            with self.assertRaises(manager.Refuse):
                manager.verify_identity(bad, saved)

    def test_owned_family_only_adopts_exact_descendants(self):
        child = FakeProcess(pid=11, created=124)
        parent = FakeProcess(children=[child])
        record = dict(processes=[manager.identity(parent)])
        with patch.object(manager.psutil, 'Process', return_value=parent):
            self.assertEqual({p.pid for p in manager.owned_family(record)}, {10, 11})
            parent.descendants = [FakeProcess(pid=12, argv=['python.exe', 'other.py'])]
            with self.assertRaises(manager.Refuse):
                manager.owned_family(record)

    def test_verified_system_conhost_is_skipped_not_adopted(self):
        exe = r'X:\Windows\System32\conhost.exe'
        normalized = manager.normalized_windows_path(exe)
        python = FakeProcess(pid=11, created=124)
        for argv_exe in (exe, '\\??\\'+exe, '\\\\?\\'+exe):
            console = FakeProcess(pid=12, created=124, argv=[argv_exe, '0x4'], executable=exe)
            parent = FakeProcess(children=[console, python])
            record = dict(processes=[manager.identity(parent)])
            with patch.object(manager, 'console_host_exe', return_value=normalized), \
                 patch.object(manager.psutil, 'Process', return_value=parent):
                self.assertEqual({p.pid for p in manager.owned_family(record)}, {10, 11})
            self.assertFalse(console.terminated)

    def test_conhost_name_alone_or_older_process_is_not_trusted(self):
        exe = r'X:\Windows\System32\conhost.exe'
        for argv_exe, actual_exe, created in ((r'X:\Temp\conhost.exe', exe, 124),
                                            (exe, r'X:\Temp\conhost.exe', 124),
                                            (exe, exe, 100)):
            console = FakeProcess(pid=12, created=created, argv=[argv_exe, '0x4'], executable=actual_exe)
            parent = FakeProcess(children=[console])
            record = dict(processes=[manager.identity(parent)])
            with patch.object(manager, 'console_host_exe', return_value=manager.normalized_windows_path(exe)), \
                 patch.object(manager.psutil, 'Process', return_value=parent):
                with self.assertRaises(manager.Refuse):
                    manager.owned_family(record)

    def test_loading_probe_is_not_adopted_by_status_and_blocks_strict_stop(self):
        server = FakeProcess(pid=11, created=124)
        probe = FakeProcess(pid=12, created=124, argv=['python.exe', '-c', 'hardware_probe()'])
        parent = FakeProcess(children=[server, probe])
        record = dict(schema=1, environment='torch280', status='starting',
                      processes=[manager.identity(parent)])
        with patch.object(manager.psutil, 'Process', side_effect=lambda pid: {10: parent, 11: server}[pid]), \
             patch.object(manager, 'listeners', return_value=[]), \
             patch.object(manager, 'write_runtime'):
            state = manager.status_locked(record)
            self.assertEqual(state['status'], 'starting')
            self.assertEqual(state['process_count'], 2)
            with self.assertRaises(manager.Refuse):
                manager.owned_family(record)
        with patch.object(manager.psutil, 'Process', side_effect=lambda pid: {10: parent, 11: server}[pid]), \
             patch.object(manager, 'listeners', return_value=[listener(11)]), \
             patch.object(manager, 'health', return_value=dict(status='ready', busy=False)), \
             patch.object(manager, 'write_runtime'):
            self.assertTrue(manager.status_locked(record)['ready'])
            self.assertEqual({entry['pid'] for entry in record['processes']}, {10, 11})
        self.assertFalse(probe.terminated)

    def test_ignored_probe_cannot_own_listener_or_bypass_saved_pid_identity(self):
        probe = FakeProcess(pid=12, created=124, argv=['python.exe', '-c', 'hardware_probe()'])
        parent = FakeProcess(children=[probe])
        record = dict(schema=1, environment='torch280', status='starting',
                      processes=[manager.identity(parent)])
        with patch.object(manager.psutil, 'Process', return_value=parent), \
             patch.object(manager, 'listeners', return_value=[listener(12)]):
            with self.assertRaisesRegex(manager.Refuse, 'unowned_listener'):
                manager.status_locked(record)
        reused = FakeProcess(created=parent.created+1)
        with patch.object(manager.psutil, 'Process', return_value=reused):
            with self.assertRaisesRegex(manager.Refuse, 'pid_reused_or_identity_changed'):
                manager.owned_family(record, strict_children=False)

    def test_listener_must_match_owned_pid_and_loopback(self):
        process = FakeProcess()
        for connections, expected in (([listener(10)], True), ([listener(99)], False),
                                      ([listener(10, '0.0.0.0')], False), ([], False)):
            with patch.object(manager, 'listeners', return_value=connections):
                self.assertEqual(manager.listener_is_owned([process]), expected)

    def test_environment_isolation_does_not_inherit_overlays(self):
        with patch.dict(manager.os.environ, {'PYTHONPATH':'unrelated', 'PYTHONHOME':'unrelated'}):
            baseline = manager.process_environment('baseline')
            optimized = manager.process_environment('torch280')
        self.assertNotIn('PYTHONPATH', baseline)
        self.assertNotIn('PYTHONHOME', baseline)
        self.assertEqual(optimized['PYTHONPATH'], str(manager.ROOT/'torch280-overlay'))
        self.assertEqual(baseline['HF_HUB_OFFLINE'], '1')

    def test_busy_or_loading_stop_never_terminates(self):
        process = FakeProcess()
        record = dict(schema=1, environment='baseline', status='running', processes=[manager.identity(process)])
        for state in (dict(status='ready', ready=True, busy=True), dict(status='starting', ready=False, busy=None)):
            with patch.object(manager, 'manager_lock', return_value=nullcontext()), \
                 patch.object(manager, 'read_runtime', return_value=record), \
                 patch.object(manager, 'status_locked', return_value=state), \
                 patch.object(manager, 'owned_family', return_value=[process]):
                with self.assertRaises(manager.Refuse):
                    manager.stop()
            self.assertFalse(process.terminated)

    def test_second_health_busy_check_prevents_stop(self):
        process = FakeProcess()
        record = dict(schema=1, environment='baseline', status='running', processes=[manager.identity(process)])
        with patch.object(manager, 'manager_lock', return_value=nullcontext()), \
             patch.object(manager, 'read_runtime', return_value=record), \
             patch.object(manager, 'status_locked', return_value=dict(status='ready', ready=True, busy=False)), \
             patch.object(manager, 'owned_family', return_value=[process]), \
             patch.object(manager, 'listener_is_owned', return_value=True), \
             patch.object(manager, 'health', return_value=dict(status='ready', busy=True)):
            with self.assertRaises(manager.Refuse):
                manager.stop()
        self.assertFalse(process.terminated)

    def test_idle_owned_family_is_stopped_and_recorded(self):
        process = FakeProcess()
        record = dict(schema=1, environment='baseline', status='running', processes=[manager.identity(process)])
        with patch.object(manager, 'manager_lock', return_value=nullcontext()), \
             patch.object(manager, 'read_runtime', return_value=record), \
             patch.object(manager, 'status_locked', return_value=dict(status='ready', ready=True, busy=False)), \
             patch.object(manager, 'owned_family', return_value=[process]), \
             patch.object(manager, 'listener_is_owned', return_value=True), \
             patch.object(manager, 'health', return_value=dict(status='ready', busy=False)), \
             patch.object(manager.psutil, 'wait_procs', return_value=([process], [])), \
             patch.object(manager, 'listeners', return_value=[]), \
             patch.object(manager, 'write_runtime') as write:
            result = manager.stop()
        self.assertTrue(process.terminated)
        self.assertEqual(result['status'], 'stopped')
        self.assertEqual(write.call_args.args[0]['status'], 'stopped')

    def test_unknown_listener_blocks_status_and_start_without_launch(self):
        with patch.object(manager, 'listeners', return_value=[listener(99)]):
            with self.assertRaises(manager.Refuse):
                manager.status_locked(None)
            with patch.object(manager, 'manager_lock', return_value=nullcontext()), \
                 patch.object(manager, 'read_runtime', return_value=None), \
                 patch.object(manager.subprocess, 'Popen') as launch:
                with self.assertRaises(manager.Refuse):
                    manager.start('baseline', 0)
                launch.assert_not_called()

    def test_exclusive_start_refuses_existing_server_but_default_reuses_it(self):
        record = dict(schema=1, environment='torch280', status='running', processes=[])
        ready = dict(status='ready', ready=True, busy=False, environment='torch280')
        with patch.object(manager, 'manager_lock', return_value=nullcontext()), \
             patch.object(manager, 'read_runtime', return_value=record), \
             patch.object(manager, 'status_locked', return_value=ready), \
             patch.object(manager.subprocess, 'Popen') as launch:
            self.assertEqual(manager.start('torch280', 0), ready)
            with self.assertRaisesRegex(manager.Refuse, 'existing_server_cannot_be_adopted'):
                manager.start('torch280', 0, exclusive_new=True)
            launch.assert_not_called()

    def test_expected_run_id_prevents_stopping_replaced_backend(self):
        record = dict(schema=1, environment='torch280', status='running', run_id='foreign', processes=[])
        with patch.object(manager, 'manager_lock', return_value=nullcontext()), \
             patch.object(manager, 'read_runtime', return_value=record), \
             patch.object(manager, 'status_locked') as status:
            with self.assertRaisesRegex(manager.Refuse, 'backend_run_id_changed_no_stop'):
                manager.stop(expected_run_id='owned')
            status.assert_not_called()

    def test_archive_and_runtime_updates_preserve_existing_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root/'local-server-runtime.json'
            old = dict(schema=1, environment='baseline', status='stopped', processes=[])
            runtime.write_text(json.dumps(old), 'utf-8')
            results = root/'results'
            results.mkdir()
            unchanged = results/'unfinished.json'
            unchanged.write_text('{"status":"running"}', 'utf-8')
            with patch.object(manager, 'ROOT', root), patch.object(manager, 'RUNTIME', runtime):
                manager.archive_runtime()
                manager.write_runtime(dict(old, environment='torch280'))
            history = list((root/'runtime-history').glob('*.json'))
            self.assertEqual(len(history), 1)
            self.assertEqual(json.loads(history[0].read_text('utf-8')), old)
            self.assertEqual(unchanged.read_text('utf-8'), '{"status":"running"}')


if __name__ == '__main__':
    unittest.main()
