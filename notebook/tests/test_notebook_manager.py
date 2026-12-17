from contextlib import nullcontext, redirect_stderr, redirect_stdout
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from notebook_vlm import manager as m


INSTANCE = 'c79a226a-8765-46fe-af87-50e83ac30ffd'


class FakeProcess:
    def __init__(self, pid=10, created=990, argv=None, children=()):
        self.pid, self.created = pid, created
        self.argv = m.worker_command() if argv is None else argv
        self.descendants = list(children)
    def cmdline(self):
        return self.argv
    def create_time(self):
        return self.created
    def children(self, recursive=True):
        return self.descendants


def record(process=None):
    process = process or FakeProcess()
    return dict(schema=1, group_id='2d05030a-774d-4408-91ed-fc3cb89670d3', status='running',
                backend_run_id='owned-run', worker=dict(started_at=990, instance_id=INSTANCE,
                                                        processes=[m.worker_identity(process)]))


def worker_state(**overrides):
    return dict(dict(schema=1, instance_id=INSTANCE, pid=10, phase='ready', connected=True,
                     backend_status='ready', backend_busy=False, updated_at=1000,
                     active_job=False, error_code=None), **overrides)


class NotebookManagerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for name, value in [('ROOT', root), ('RUNTIME', root/'runtime.json'),
                            ('STATE', root/'state.json'), ('STOP', root/'stop.json')]:
            patcher = patch.object(m, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_state(self, state):
        m.STATE.write_text(json.dumps(state), 'utf-8')

    def test_worker_identity_rejects_pid_reuse_or_wrong_command(self):
        process = FakeProcess()
        saved = m.worker_identity(process)
        self.assertEqual(m.verify_worker(process, saved), saved)
        for bad in (FakeProcess(created=991), FakeProcess(argv=['python.exe', '-m', 'other'])):
            with self.assertRaises(m.Refuse):
                m.verify_worker(bad, saved)

    def test_worker_family_skips_verified_console_but_not_unknown_child(self):
        python = FakeProcess(pid=11, created=991)
        console = FakeProcess(pid=12, created=991, argv=['conhost.exe'])
        process = FakeProcess(children=[console, python])
        with patch.object(m.psutil, 'Process', return_value=process), \
             patch.object(m.backend, 'is_console_host_descendant', side_effect=lambda child, parent: child is console):
            self.assertEqual({p.pid for p in m.worker_family(record(process))}, {10, 11})
        with patch.object(m.psutil, 'Process', return_value=process), \
             patch.object(m.backend, 'is_console_host_descendant', return_value=False):
            with self.assertRaises(m.Refuse):
                m.worker_family(record(process))

    def test_state_requires_fresh_instance_pid_and_safe_types(self):
        original = worker_state()
        self.write_state(original)
        self.assertEqual(m.checked_worker_state(record(), [FakeProcess()], now=1001), original)
        bad_values = [dict(updated_at=990), dict(updated_at=1005), dict(pid=99), dict(connected=1),
                      dict(active_job='false'), dict(instance_id='c79a226a-8765-46fe-af87-50e83ac30ffe'),
                      dict(error_code='private URL or token'), dict(updated_at=float('nan'))]
        for change in bad_values:
            self.write_state(worker_state(**change))
            with self.subTest(change=change), self.assertRaises(m.Refuse):
                m.checked_worker_state(record(), [FakeProcess()], now=1001)

    def test_loaded_gpu_is_not_ready_until_worker_has_pc_connection(self):
        process = FakeProcess()
        value = record(process)
        self.write_state(worker_state(phase='backoff', connected=False))
        with patch.object(m, 'worker_family', return_value=[process]), \
             patch.object(m, 'backend_owned', return_value=True), \
             patch.object(m.backend, 'status', return_value=dict(status='ready', ready=True, busy=False)), \
             patch.object(m.time, 'time', return_value=1001):
            state = m.snapshot_locked(value)
        self.assertFalse(state['ready'])
        self.assertFalse(state['connected'])
        self.assertEqual(state['status'], 'backoff')

    def test_fresh_connected_backend_is_ready_and_busy_is_separate(self):
        process = FakeProcess()
        value = record(process)
        self.write_state(worker_state(phase='busy', backend_busy=True, active_job=True))
        with patch.object(m, 'worker_family', return_value=[process]), \
             patch.object(m, 'backend_owned', return_value=True), \
             patch.object(m.backend, 'status', return_value=dict(status='ready', ready=True, busy=True)), \
             patch.object(m.time, 'time', return_value=1001):
            state = m.snapshot_locked(value)
        self.assertTrue(state['ready'])
        self.assertTrue(state['busy'])
        self.assertNotIn('instance_id', state)

    def test_stale_worker_refuses_stop_without_gpu_action(self):
        value = record()
        self.write_state(worker_state(updated_at=950))
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=value), \
             patch.object(m, 'worker_family', return_value=[FakeProcess()]), \
             patch.object(m.time, 'time', return_value=1001), \
             patch.object(m.backend, 'stop') as stop:
            with self.assertRaisesRegex(m.Refuse, 'worker_state_unavailable_or_stale'):
                m.stop(0)
            stop.assert_not_called()
        self.assertFalse(m.STOP.exists())

    def test_busy_worker_receives_graceful_stop_then_gpu_stops_after_exit(self):
        value = record()
        self.write_state(worker_state(phase='busy', backend_busy=True, active_job=True))
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=value), \
             patch.object(m, 'worker_family', side_effect=[[FakeProcess()], []]), \
             patch.object(m.time, 'time', return_value=1001), \
             patch.object(m, 'backend_owned', return_value=True), \
             patch.object(m.backend, 'stop') as stop:
            result = m.stop(0)
            stop.assert_called_once_with(expected_run_id='owned-run')
        self.assertEqual(json.loads(m.STOP.read_text()), {'instance_id': INSTANCE})
        self.assertEqual(result['status'], 'stopped')
        self.assertIsNone(json.loads(m.RUNTIME.read_text())['worker'])

    def test_drain_timeout_never_force_stops_worker_or_gpu(self):
        value = record()
        self.write_state(worker_state(phase='busy', active_job=True))
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=value), \
             patch.object(m, 'worker_family', return_value=[FakeProcess()]), \
             patch.object(m.time, 'time', return_value=1001), \
             patch.object(m.backend, 'stop') as stop:
            with self.assertRaisesRegex(m.Refuse, 'worker_drain_timeout_no_force_stop'):
                m.stop(0)
            stop.assert_not_called()

    def test_foreign_backend_run_is_never_stopped(self):
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=record()), \
             patch.object(m, 'worker_family', return_value=[]), \
             patch.object(m, 'backend_owned', return_value=False), \
             patch.object(m.backend, 'stop') as stop:
            with self.assertRaisesRegex(m.Refuse, 'backend_ownership_lost_no_stop'):
                m.stop(0)
            stop.assert_not_called()

    def test_start_does_not_adopt_independent_t079_server(self):
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=None), \
             patch.object(m.Path, 'is_file', return_value=True), \
             patch.object(m.backend, 'start', side_effect=m.backend.Refuse('existing_server_cannot_be_adopted')) as start, \
             patch.object(m, '_spawn_worker') as spawn:
            with self.assertRaises(m.backend.Refuse):
                m.start(0)
            start.assert_called_once_with('torch280', 0, exclusive_new=True)
            spawn.assert_not_called()

    def test_start_sequences_exclusive_gpu_ready_then_worker(self):
        events = []
        ready = dict(status='ready', ready=True, worker_process_count=1)
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=None), \
             patch.object(m.Path, 'is_file', return_value=True), \
             patch.object(m.backend, 'start', side_effect=lambda *a, **kw: events.append('gpu_start')), \
             patch.object(m.backend, 'read_runtime', return_value={'run_id':'new-owned'}), \
             patch.object(m, '_wait_backend_ready', side_effect=lambda *a: events.append('gpu_ready') or True), \
             patch.object(m, '_spawn_worker', side_effect=lambda *a: events.append('worker_start')), \
             patch.object(m, 'snapshot_locked', return_value=ready):
            self.assertEqual(m.start(0), ready)
        self.assertEqual(events, ['gpu_start', 'gpu_ready', 'worker_start'])
        self.assertEqual(json.loads(m.RUNTIME.read_text())['backend_run_id'], 'new-owned')

    def test_worker_environment_removes_model_overlay(self):
        with patch.dict(m.os.environ, {'PYTHONPATH':'torch280-overlay', 'PYTHONHOME':'other'}):
            environment = m.worker_environment()
        self.assertNotIn('PYTHONPATH', environment)
        self.assertNotIn('PYTHONHOME', environment)
        self.assertEqual(environment['PYTHONUTF8'], '1')

    def test_existing_worker_waits_through_backoff_until_ready_without_spawn(self):
        value = record()
        waiting = dict(status='backoff', ready=False, connected=False, busy=False,
                       backend_status='ready', worker_process_count=2, error_code='connection_failed')
        ready = dict(waiting, status='ready', ready=True, connected=True, error_code=None)
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=value), \
             patch.object(m.Path, 'is_file', return_value=True), \
             patch.object(m, 'worker_family', return_value=[FakeProcess()]), \
             patch.object(m, 'snapshot_locked', side_effect=[waiting, ready]) as snapshot, \
             patch.object(m.time, 'sleep') as sleep, \
             patch.object(m.backend, 'start') as gpu_start, \
             patch.object(m, '_spawn_worker') as spawn:
            self.assertEqual(m.start(120), ready)
        self.assertEqual(snapshot.call_count, 2)
        sleep.assert_called_once_with(.5)
        gpu_start.assert_not_called()
        spawn.assert_not_called()

    def test_existing_worker_timeout_keeps_same_worker_and_backend_running(self):
        value = record()
        before = copy.deepcopy(value)
        waiting = dict(status='backoff', ready=False, connected=False, busy=False,
                       backend_status='ready', worker_process_count=2, error_code='connection_failed')
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=value), \
             patch.object(m.Path, 'is_file', return_value=True), \
             patch.object(m, 'worker_family', return_value=[FakeProcess()]), \
             patch.object(m, 'snapshot_locked', return_value=waiting), \
             patch.object(m.backend, 'start') as gpu_start, \
             patch.object(m.backend, 'stop') as gpu_stop, \
             patch.object(m, '_spawn_worker') as spawn:
            self.assertEqual(m.start(0), waiting)
        self.assertEqual(value, before)
        gpu_start.assert_not_called()
        gpu_stop.assert_not_called()
        spawn.assert_not_called()

    def test_existing_ready_busy_worker_returns_immediately(self):
        ready = dict(status='busy', ready=True, connected=True, busy=True,
                     backend_status='ready', worker_process_count=2, error_code=None)
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=record()), \
             patch.object(m.Path, 'is_file', return_value=True), \
             patch.object(m, 'worker_family', return_value=[FakeProcess()]), \
             patch.object(m, 'snapshot_locked', return_value=ready), \
             patch.object(m.time, 'sleep') as sleep, \
             patch.object(m, '_spawn_worker') as spawn:
            self.assertEqual(m.start(120), ready)
        sleep.assert_not_called()
        spawn.assert_not_called()

    def test_stopped_record_does_not_inspect_old_worker_pids_for_status_or_start(self):
        old = dict(record(), status='stopped')
        ready = dict(status='ready', ready=True, connected=True, worker_process_count=2)
        with patch.object(m.psutil, 'Process') as process, \
             patch.object(m, 'backend_owned', return_value=True), \
             patch.object(m.backend, 'status', return_value=dict(status='stopped', ready=False, busy=False)):
            self.assertEqual(m.worker_family(old), [])
            self.assertEqual(m.snapshot_locked(old)['status'], 'stopped')
            process.assert_not_called()
        with patch.object(m, 'manager_lock', return_value=nullcontext()), \
             patch.object(m, 'read_runtime', return_value=old), \
             patch.object(m.Path, 'is_file', return_value=True), \
             patch.object(m.psutil, 'Process') as process, \
             patch.object(m.backend, 'start') as start, \
             patch.object(m.backend, 'read_runtime', return_value={'run_id':'fresh-run'}), \
             patch.object(m, '_wait_backend_ready', return_value=True), \
             patch.object(m, '_spawn_worker'), \
             patch.object(m, '_wait_worker_ready', return_value=ready):
            self.assertEqual(m.start(0), ready)
            start.assert_called_once_with('torch280', 0, exclusive_new=True)
            process.assert_not_called()

    def test_human_connection_wait_remains_not_ready_and_is_journaled(self):
        waiting = dict(status='backoff', ready=False, connected=False, busy=False,
                       backend_status='ready', worker_process_count=2, error_code='connection_failed')
        output = io.StringIO()
        with patch.object(m, 'start', return_value=waiting), redirect_stdout(output):
            self.assertEqual(m.main(['start', '--human', '--wait-seconds', '0']), 2)
        text = output.getvalue()
        self.assertIn('모델 준비 완료 · PC 연결 대기', text)
        self.assertIn('[backoff, connection_failed]', text)
        self.assertNotIn('노트북 서버 준비 완료 · PC 연결됨', text)
        row = json.loads((m.ROOT/'launcher-attempts.jsonl').read_text('utf-8'))
        self.assertEqual((row['action'], row['exit'], row['ready'], row['connected']), ('start', 2, False, False))

    def test_json_contract_preserved_and_sensitive_exception_message_is_omitted(self):
        ready = dict(status='ready', ready=True, connected=True, busy=False, backend_status='ready')
        output = io.StringIO()
        with patch.object(m, 'start', return_value=ready), redirect_stdout(output):
            self.assertEqual(m.main(['start']), 0)
        self.assertEqual(json.loads(output.getvalue()), ready)
        output = io.StringIO()
        with patch.object(m, 'start', side_effect=m.Refuse('PRIVATE URL AND CREDENTIAL')), redirect_stdout(output):
            self.assertEqual(m.main(['start']), 1)
        self.assertEqual(json.loads(output.getvalue()), dict(status='refused', ready=False, error_code='Refuse'))
        journal = (m.ROOT/'launcher-attempts.jsonl').read_text('utf-8')
        self.assertEqual(len(journal.splitlines()), 2)
        self.assertNotIn('PRIVATE', journal+output.getvalue())

    def test_attempt_journal_uses_only_allowlisted_fields(self):
        result = dict(status='ready', ready=True, connected=True, busy=False, backend_status='ready',
                      error_code=None, token='PRIVATE', response={'now':'PRIVATE'}, pid=12345,
                      url='https://private.test', runtime_path='PRIVATE')
        m.append_attempt('start', result, 0)
        raw = (m.ROOT/'launcher-attempts.jsonl').read_text('utf-8')
        row = json.loads(raw)
        self.assertEqual(set(row), {'time','action','exit','status','ready','connected','busy','backend_status','error_code'})
        self.assertNotIn('PRIVATE', raw)
        self.assertNotIn('private.test', raw)
        m.append_attempt('start', dict(status=['PRIVATE'], ready='true', connected=1,
                                      busy={}, backend_status={'private':'PRIVATE'},
                                      error_code={'private':'PRIVATE'}), 1)
        rows = (m.ROOT/'launcher-attempts.jsonl').read_text('utf-8').splitlines()
        malformed = json.loads(rows[-1])
        self.assertEqual(malformed['status'], 'unknown')
        self.assertEqual(malformed['error_code'], 'unknown_error')
        self.assertTrue(all(malformed[key] is None for key in ('ready','connected','busy','backend_status')))
        self.assertNotIn('PRIVATE', rows[-1])

    def test_journal_failure_is_separate_diagnostic_and_does_not_fail_success(self):
        ready = dict(status='ready', ready=True, connected=True, busy=False, backend_status='ready')
        output, diagnostic = io.StringIO(), io.StringIO()
        with patch.object(m, 'start', return_value=ready), \
             patch.object(m, 'append_attempt', side_effect=OSError('PRIVATE FILE')), \
             redirect_stdout(output), redirect_stderr(diagnostic):
            self.assertEqual(m.main(['start']), 0)
        self.assertEqual(json.loads(output.getvalue()), ready)
        self.assertEqual(json.loads(diagnostic.getvalue()),
                         dict(diagnostic='attempt_journal_failed', error_code='OSError'))
        self.assertNotIn('PRIVATE', output.getvalue()+diagnostic.getvalue())


if __name__ == '__main__':
    unittest.main()
