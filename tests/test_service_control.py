import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import service_control as ctl
import service_host as host


def process(pid, parent, command, created='original'):
    return dict(ProcessId=pid, ParentProcessId=parent, CommandLine=command, CreationDate=created)


def result(output='', code=0):
    return subprocess.CompletedProcess([], code, output, '')


class ServiceControlTests(unittest.TestCase):
    def test_only_this_checkout_services_and_their_children_are_selected(self):
        rows = [
            process(1, 0, r'"C:\FixtureRepo\.venv\Scripts\pythonw.exe" C:\FixtureRepo\tools\service_host.py'),
            process(2, 1, r'C:\Python\pythonw.exe C:\FixtureRepo\tools\service_host.py'),
            process(3, 2, 'wsl.exe -d Ubuntu-22.04 --exec /bin/sleep infinity'),
            process(4, 0, r'"C:\FixtureRepo\outputs\vlm-env\Scripts\python.exe" -u -m proactive.vlm_server --preload'),
            process(5, 4, r'C:\Python\python.exe -u -m proactive.vlm_server'),
            process(6, 0, r'"C:\Other\.venv\Scripts\python.exe" -m uvicorn server.main:app'),
            process(7, 0, r'C:\FixtureRepo\.venv\Scripts\python.exe -m pc_test_app.server'),
            process(8, 0, r'C:\FixtureRepo\.venv\Scripts\python.exe -m uvicorn server.main:application'),
            process(9, 0, None),
        ]
        self.assertEqual({p['ProcessId'] for p in ctl.owned_processes(rows, Path('C:/FixtureRepo'))}, {1, 2, 3, 4, 5})

    def test_reused_pid_is_not_killed(self):
        old = process(12, 0, 'old')
        with patch.object(ctl, 'processes', return_value=[process(12, 0, 'new', 'later')]), patch.object(ctl, 'run') as run:
            ctl.stop_processes([old])
        run.assert_not_called()

    def test_foreign_container_keeps_docker_running(self):
        with patch.object(ctl, 'run', side_effect=[result('28'), result(), result('other-db')]) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                ctl.stop_docker()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertTrue(all(command[:3] == ctl.DOCKER for command in commands))
        self.assertNotIn(['docker', 'desktop', 'stop', '--timeout', '45'], commands)
        self.assertIn('stop', commands[1])
        self.assertNotIn('down', commands[1])

    def test_empty_docker_is_closed_without_deleting_volumes(self):
        with patch.object(ctl, 'run', return_value=result()) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                ctl.stop_docker()
        self.assertEqual(run.call_args_list[-1].args[0], ['docker', 'desktop', 'stop', '--timeout', '45'])
        self.assertFalse(any('-v' in c.args[0] or 'down' in c.args[0] for c in run.call_args_list))

    def test_stopped_docker_is_not_launched(self):
        with patch.object(ctl, 'run', return_value=result(code=1)) as run:
            with contextlib.redirect_stdout(io.StringIO()):
                ctl.stop_docker()
        self.assertEqual(run.call_count, 1)

    def test_active_wsl_is_not_force_terminated(self):
        with patch.object(ctl, 'running_distros', return_value={'Ubuntu-22.04', 'Debian'}), patch.object(ctl, 'run') as run:
            with contextlib.redirect_stdout(io.StringIO()):
                ctl.release_wsl(wait_seconds=0)
        run.assert_not_called()

    def test_idle_wsl_vm_is_released(self):
        with patch.object(ctl, 'running_distros', return_value=set()), patch.object(ctl, 'run') as run:
            ctl.release_wsl(wait_seconds=0)
        run.assert_called_once_with(['wsl.exe', '--shutdown'])

    def test_stop_latches_before_task_and_does_not_wake_ubuntu(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            flag = state / 'stop.requested'
            def scheduled_stop(script):
                self.assertTrue(flag.exists())
            with patch.multiple(ctl, STATE=state, STOP_FILE=flag), \
                 patch.object(ctl, 'powershell', side_effect=scheduled_stop), \
                 patch.object(ctl, 'processes', return_value=[]), \
                 patch.object(ctl, 'running_distros', return_value=set()), \
                 patch.object(ctl, 'wsl') as wsl, \
                 patch.object(ctl, 'stop_docker'), patch.object(ctl, 'release_wsl'):
                self.assertEqual(ctl.stop(), 0)
                self.assertEqual(ctl.stop(), 0)  # repeated stop
                wsl.assert_not_called()

    def test_failure_is_reported_but_other_shutdown_steps_still_run(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.multiple(ctl, STATE=Path(directory), STOP_FILE=Path(directory) / 'stop'), \
                 patch.object(ctl, 'processes', return_value=[]), patch.object(ctl, 'powershell'), \
                 patch.object(ctl, 'running_distros', return_value={'Ubuntu-22.04'}), \
                 patch.object(ctl, 'wsl', side_effect=RuntimeError('test stop failed')), \
                 patch.object(ctl, 'stop_docker') as docker, patch.object(ctl, 'release_wsl') as release:
                self.assertEqual(ctl.stop(), 1)
                docker.assert_called_once()
                release.assert_called_once()

    def test_stop_disables_only_qwen_when_ubuntu_running(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.multiple(ctl, STATE=Path(directory), STOP_FILE=Path(directory) / 'stop'), \
                 patch.object(ctl, 'processes', return_value=[]), patch.object(ctl, 'powershell'), \
                 patch.object(ctl, 'running_distros', return_value={'Ubuntu-22.04'}), \
                 patch.object(ctl, 'wsl') as wsl, \
                 patch.object(ctl, 'stop_docker'), patch.object(ctl, 'release_wsl'):
                self.assertEqual(ctl.stop(), 0)
                self.assertEqual(wsl.call_args_list, [
                    call('systemctl', 'disable', '--now', 'mindmate-qwen-tts.service'),
                    call('pkill', '-f', '^mindmate-wsl-keepalive infinity$', required=False),
                ])

    def test_voice_readiness_requires_the_warmed_default(self):
        for status, model, warmed, expected in [
            ('ready', None, False, False), ('ready', 'qwen-0.6b', True, False),
            ('ready', 'voxcpm2', True, False), ('warming', 'qwen-1.7b', True, False),
            ('ready', 'qwen-1.7b', False, False), ('ready', 'qwen-1.7b', True, True),
        ]:
            health = dict(status=status, loaded_model=model, warmed=warmed)
            with patch.object(ctl, 'health_json', side_effect=[{'status':'ok'}, {'db':'ok'}, health]) as get:
                self.assertEqual(ctl.pc_health()['voice'], expected)
                self.assertEqual(get.call_args.args[0], 'http://127.0.0.1:18786/health')

    def test_voxcpm_conflict_or_failed_check_preserves_latch_and_starts_nothing(self):
        for probe in (
            result('LoadState=loaded\nActiveState=inactive\nUnitFileState=enabled'),
            result('LoadState=loaded\nActiveState=active\nUnitFileState=disabled'),
            result('LoadState=loaded\nActiveState=activating\nUnitFileState=disabled'),
            result(code=1),
        ):
            with self.subTest(output=probe.stdout), tempfile.TemporaryDirectory() as directory:
                flag = Path(directory) / 'stop'
                flag.touch()
                with patch.multiple(ctl, STATE=Path(directory), STOP_FILE=flag), \
                     patch.object(ctl, 'load_settings_mode', return_value='local'), \
                     patch.object(ctl, 'require_matching_host'), patch.object(ctl, 'start_postgres') as db, \
                     patch.object(ctl, 'wsl', return_value=probe) as wsl, patch.object(ctl.subprocess, 'Popen') as launch:
                    with self.assertRaisesRegex(RuntimeError, 'Qwen3-TTS 1.7B'):
                        ctl.start()
                    self.assertTrue(flag.exists())
                    db.assert_not_called()
                    launch.assert_not_called()
                    wsl.assert_called_once_with('systemctl', 'show', 'mindmate-voxcpm-tts.service',
                                                '--property=LoadState,ActiveState,UnitFileState', required=False)

    def test_cosyvoice_running_or_enabled_prevents_qwen_start(self):
        for probe in (
            result('LoadState=loaded\nActiveState=inactive\nUnitFileState=enabled'),
            result('LoadState=loaded\nActiveState=active\nUnitFileState=disabled'),
            result(code=1),
        ):
            with self.subTest(output=probe.stdout), \
                 patch.object(ctl, 'load_settings_mode', return_value='worker'), \
                 patch.object(ctl, 'require_matching_host'), patch.object(ctl, 'start_postgres') as db, \
                 patch.object(ctl, 'wsl', side_effect=[
                     result('LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled'), probe]) as wsl:
                with self.assertRaisesRegex(RuntimeError, 'mindmate-tts.service'):
                    ctl.start()
                db.assert_not_called()
                self.assertEqual(wsl.call_args.args[:3], ('systemctl', 'show', 'mindmate-tts.service'))

    def test_qwen_unit_has_no_cosyvoice_dependency(self):
        unit = (ctl.ROOT / 'tools/services/mindmate-qwen-tts.service.example').read_text(encoding='utf-8')
        self.assertNotIn('mindmate-tts.service', unit)
        self.assertIn('WantedBy=multi-user.target', unit)

    def test_start_clears_latch_and_reenables_only_qwen(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            flag = state / 'stop.requested'
            flag.touch()
            with patch.multiple(ctl, STATE=state, STOP_FILE=flag), \
                 patch.object(ctl, 'load_settings_mode', return_value='local'), \
                 patch.object(ctl, 'require_matching_host'), patch.object(ctl, 'start_postgres'), \
                 patch.object(ctl, 'wait_for_pc_ready', return_value=dict(api=True, db=True, voice=True)), \
                 patch.object(ctl, 'wsl', return_value=result('LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled')) as wsl, \
                 patch.object(ctl.subprocess, 'Popen') as launch:
                self.assertEqual(ctl.start(), 0)
                self.assertFalse(flag.exists())
                self.assertEqual(wsl.call_args_list, [
                    call('systemctl', 'show', 'mindmate-voxcpm-tts.service',
                         '--property=LoadState,ActiveState,UnitFileState', required=False),
                    call('systemctl', 'show', 'mindmate-tts.service',
                         '--property=LoadState,ActiveState,UnitFileState', required=False),
                    call('systemctl', 'add-wants', 'multi-user.target', 'mindmate-qwen-tts.service'),
                    call('systemctl', 'start', 'mindmate-qwen-tts.service', timeout=60),
                ])
                self.assertIn('service_host.py', launch.call_args.args[0][1])

    def test_worker_start_succeeds_when_pc_ready_but_notebook_disconnected(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            stdout = io.StringIO()
            with patch.multiple(ctl, STATE=state, STOP_FILE=state/'stop'), \
                 patch.object(ctl, 'load_settings_mode', return_value='worker'), \
                 patch.object(ctl, 'require_matching_host'), patch.object(ctl, 'start_postgres'), \
                 patch.object(ctl, 'wsl', return_value=result('LoadState=not-found\nActiveState=inactive', 4)), \
                 patch.object(ctl.subprocess, 'Popen') as launch, \
                 patch.object(ctl, 'wait_for_pc_ready', return_value=dict(api=True, db=True, voice=True)), \
                 patch.object(ctl, 'worker_health', return_value=dict(status='unavailable', connected=False, busy=False)), \
                 contextlib.redirect_stdout(stdout):
                self.assertEqual(ctl.start(), 0)
            self.assertEqual(launch.call_count, 1)
            self.assertIn('service_host.py', launch.call_args.args[0][1])
            self.assertIn('disconnected', stdout.getvalue())
            self.assertIn('Qwen3-TTS 1.7B', stdout.getvalue())
            self.assertNotIn('VoxCPM2', stdout.getvalue())
            self.assertNotIn('CosyVoice', stdout.getvalue())
            self.assertIn('will not start a local VLM fallback', stdout.getvalue())

    def test_invalid_mode_fails_before_starting_or_clearing_latch(self):
        with tempfile.TemporaryDirectory() as directory:
            flag = Path(directory)/'stop'
            flag.touch()
            with patch.object(ctl, 'STOP_FILE', flag), \
                 patch.object(ctl, 'load_settings_mode', side_effect=ValueError('invalid mode')), \
                 patch.object(ctl, 'start_postgres') as database, patch.object(ctl, 'wsl') as wsl:
                with self.assertRaises(ValueError): ctl.start()
            self.assertTrue(flag.exists())
            database.assert_not_called()
            wsl.assert_not_called()

    def test_existing_database_is_started_without_up_or_recreation(self):
        with patch.object(ctl, 'run', side_effect=[result('29'), result('container-id'), result()]) as run:
            ctl.start_postgres()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[-1][-2:], ['start', 'postgres'])
        self.assertIn('--all', commands[-2])
        self.assertTrue(all('up' not in command and 'down' not in command and 'create' not in command for command in commands))

    def test_missing_database_does_not_create_a_new_container(self):
        with patch.object(ctl, 'run', side_effect=[result('29'), result('')]) as run:
            with self.assertRaisesRegex(RuntimeError, 'No existing MindMate PostgreSQL'):
                ctl.start_postgres()
        self.assertEqual(run.call_count, 2)

    def test_readiness_requires_api_database_and_voice_only(self):
        with patch.object(ctl, 'pc_health', return_value=dict(api=True, db=True, voice=True)), \
             patch.object(ctl, 'worker_health') as worker:
            self.assertTrue(all(ctl.wait_for_pc_ready(timeout=0).values()))
            worker.assert_not_called()
        with patch.object(ctl, 'pc_health', return_value=dict(api=True, db=False, voice=True)):
            with self.assertRaisesRegex(RuntimeError, 'db'):
                ctl.wait_for_pc_ready(timeout=0)

    def test_mode_switch_requires_explicit_stop_of_old_supervisor(self):
        for current in ('local', 'unknown'):
            with patch.object(ctl, 'host_runtime_mode', return_value=current):
                with self.assertRaisesRegex(RuntimeError, 'stop_pc_server.cmd'):
                    ctl.require_matching_host('worker')
        for current in (None, 'worker'):
            with patch.object(ctl, 'host_runtime_mode', return_value=current):
                ctl.require_matching_host('worker')

    def test_worker_health_uses_private_token_without_printing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            token = 'example-test-token-value-12345678'
            (Path(directory)/'worker.txt').write_text(token)
            with patch.object(ctl, 'ROOT', Path(directory)), \
                 patch.dict(os.environ, MINDMATE_VLM_WORKER_TOKEN_FILE='worker.txt'), \
                 patch.object(ctl, 'health_json', return_value=dict(status='ready', connected=True, busy=False)) as health, \
                 contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(ctl.worker_health(), dict(status='ready', connected=True, busy=False))
            health.assert_called_once_with('http://127.0.0.1:8000/internal/vlm/worker/health', {'Authorization':'Bearer '+token})
            self.assertNotIn(token, stdout.getvalue())

    def test_missing_worker_token_is_reported_without_request(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(ctl, 'ROOT', Path(directory)), patch.dict(os.environ, MINDMATE_VLM_WORKER_TOKEN_FILE='missing'), \
                 patch.object(ctl, 'health_json') as health:
                self.assertEqual(ctl.worker_health()['status'], 'not_configured')
                health.assert_not_called()

    def test_status_does_not_treat_notebook_offline_as_pc_failure(self):
        with patch.object(ctl, 'load_settings_mode', return_value='worker'), \
             patch.object(ctl, 'pc_health', return_value=dict(api=True, db=True, voice=True)), \
             patch.object(ctl, 'worker_health', return_value=dict(status='unavailable', connected=False, busy=False)), \
             patch.object(ctl, 'host_runtime_mode', return_value='worker'), \
             patch.object(ctl, 'start_postgres') as start_db, patch.object(ctl, 'wsl') as wsl, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ctl.status(), 0)
            start_db.assert_not_called()
            wsl.assert_not_called()

    def test_settings_keep_dotenv_override_behavior(self):
        with patch('dotenv.load_dotenv') as load, patch.dict(os.environ, MINDMATE_VLM_MODE='worker'):
            self.assertEqual(ctl.load_settings_mode(), 'worker')
            load.assert_called_once_with(ctl.ROOT/'.env', override=True)

    def test_runtime_mode_requires_matching_owned_host_pid(self):
        executable = ctl.ROOT / '.venv/Scripts/pythonw.exe'
        script = ctl.ROOT / 'tools/service_host.py'
        rows = [process(9, 0, f'"{executable}" "{script}"')]
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            with patch.object(ctl, 'STATE', state), patch.object(ctl, 'processes', return_value=rows):
                self.assertEqual(ctl.host_runtime_mode(), 'unknown')
                (state/'host.state.json').write_text(json.dumps(dict(pid=10, vlm_mode='worker')))
                self.assertEqual(ctl.host_runtime_mode(), 'unknown')
                (state/'host.state.json').write_text(json.dumps(dict(pid=9, vlm_mode='worker')))
                self.assertEqual(ctl.host_runtime_mode(), 'worker')

    def test_host_cannot_restart_after_manual_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            flag = Path(directory) / 'stop.requested'
            flag.touch()
            with patch.object(host, 'STOP_FILE', flag), patch.object(host.subprocess, 'Popen') as launch:
                host.main()
                launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
