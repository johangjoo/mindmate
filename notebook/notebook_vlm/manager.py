"""Start/stop only the owned notebook VLM backend and outbound worker group."""
import argparse
from contextlib import contextmanager
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import UUID, uuid4

import psutil

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT/'outputs/t080'
RUNTIME = ROOT/'notebook-servers-runtime.json'
STATE = ROOT/'worker-state.json'
STOP = ROOT/'worker-stop.json'
PHASES = {'starting', 'connecting', 'ready', 'busy', 'draining', 'backoff', 'stopped', 'error'}
RESULT_STATUSES = PHASES | {'refused', 'exited', 'not_loaded', 'unowned_backend',
                          'backend_ready', 'backend_starting', 'worker_state_unavailable'}
SAFE_ERROR_CODES = frozenset('''
worker_command_mismatch worker_executable_mismatch worker_pid_reused_or_identity_changed
unexpected_worker_child invalid_group_record another_notebook_manager_active
worker_state_unavailable_or_stale backend_ownership_lost backend_exited_during_start
worker_not_prepared group_is_draining worker_drain_timeout_no_force_stop
backend_ownership_lost_no_stop invalid_environment process_command_mismatch
process_executable_mismatch pid_reused_or_identity_changed windows_system_directory_unavailable
unexpected_child_creation port_occupied port_unavailable invalid_token_file
health_redirect_refused health_response_size invalid_health authenticated_health_unavailable
another_manager_active invalid_runtime_record unowned_listener existing_server_cannot_be_adopted
different_environment_running environment_not_prepared backend_run_id_changed_no_stop
server_not_idle_ready listener_identity_changed owned_process_stop_incomplete
listener_remains_do_not_force_stop state_write_failed result_delivery_failed protocol_error
connection_failed worker_start_failed
'''.split())

_spec = importlib.util.spec_from_file_location('t079_local_manager', PROJECT/'outputs/t079/manage_local.py')
backend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backend)


class Refuse(RuntimeError):
    pass


def worker_command():
    return [str(PROJECT/'.venv/Scripts/python.exe'), '-B', '-m', 'notebook_vlm.worker']


def worker_environment():
    environment = dict(os.environ, PYTHONUTF8='1')
    environment.pop('PYTHONPATH', None)
    environment.pop('PYTHONHOME', None)
    return environment


def worker_identity(process):
    argv = process.cmdline()
    if argv[1:] != worker_command()[1:]:
        raise Refuse('worker_command_mismatch')
    allowed = {os.path.normcase(worker_command()[0]),
               os.path.normcase(str(Path(sys._base_executable).resolve()))}
    if not argv or os.path.normcase(str(Path(argv[0]).resolve())) not in allowed:
        raise Refuse('worker_executable_mismatch')
    return dict(pid=process.pid, created_at=process.create_time(), cmdline=argv,
                cmdline_sha256=backend.command_hash(argv))


def verify_worker(process, saved):
    current = worker_identity(process)
    if (current['pid'] != saved['pid']
            or abs(current['created_at']-saved['created_at']) > .00001
            or current['cmdline_sha256'] != saved['cmdline_sha256']):
        raise Refuse('worker_pid_reused_or_identity_changed')
    return current


def worker_family(record):
    if record.get('status') == 'stopped':
        return []  # Historical PIDs may now belong to unrelated processes.
    found = {}
    for saved in (record.get('worker') or {}).get('processes', []):
        try:
            process = psutil.Process(saved['pid'])
            verify_worker(process, saved)
            found[process.pid] = process
        except psutil.NoSuchProcess:
            continue
    for process in list(found.values()):
        for child in process.children(recursive=True):
            if backend.is_console_host_descendant(child, process):
                continue
            worker_identity(child)
            if child.create_time() < process.create_time():
                raise Refuse('unexpected_worker_child')
            found[child.pid] = child
    return list(found.values())


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n', 'utf-8')
    temporary.replace(path)


def read_runtime():
    if not RUNTIME.exists():
        return None
    record = json.loads(RUNTIME.read_text('utf-8'))
    if (record.get('schema') != 1 or not isinstance(record.get('group_id'), str)
            or record.get('backend_run_id') is not None and not isinstance(record['backend_run_id'], str)):
        raise Refuse('invalid_group_record')
    UUID(record['group_id'])
    return record


def archive_runtime(record):
    if record is None:
        return
    folder = ROOT/'runtime-history'
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/f'{time.time_ns()}-{uuid4().hex[:8]}.json').open('x', encoding='utf-8') as output:
        json.dump(record, output, ensure_ascii=False, indent=2, allow_nan=False)


@contextmanager
def manager_lock():
    import msvcrt
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/'notebook-manager.lock').open('a+b') as file:
        if file.tell() == 0:
            file.write(b'0')
            file.flush()
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Refuse('another_notebook_manager_active') from None
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def checked_worker_state(record, family, *, now=None):
    now = time.time() if now is None else now
    try:
        data = json.loads(STATE.read_text('utf-8'))
        instance = str(UUID(data['instance_id']))
        updated = data['updated_at']
        if (data.get('schema') != 1 or data.get('phase') not in PHASES
                or type(data.get('pid')) is not int or data['pid'] not in {p.pid for p in family}
                or type(updated) not in (int, float) or not math.isfinite(updated)
                or not -2 <= now-updated < 10
                or updated < record['worker']['started_at']-.1
                or data.get('backend_status') not in ('ready', 'not_loaded', 'unavailable')
                or any(type(data.get(key)) is not bool for key in ('connected', 'backend_busy', 'active_job'))):
            raise ValueError('invalid_or_stale_state')
        if record['worker'].get('instance_id') not in (None, instance):
            raise ValueError('instance_mismatch')
        error = data.get('error_code')
        if error not in (None, '') and (not isinstance(error, str) or not re.fullmatch(r'[a-z0-9_]{1,80}', error)):
            raise ValueError('invalid_error_code')
        data['instance_id'] = instance
        return {key: data.get(key) for key in ('schema', 'instance_id', 'pid', 'phase', 'connected',
                                              'backend_status', 'backend_busy', 'updated_at', 'active_job', 'error_code')}
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        raise Refuse('worker_state_unavailable_or_stale') from None


def backend_owned(record):
    current = backend.read_runtime()
    return bool(record and record.get('backend_run_id') and current
                and current.get('run_id') == record['backend_run_id'])


def snapshot_locked(record):
    if not record:
        current = backend.status()
        return dict(status='stopped' if current['status'] in ('stopped', 'exited') else 'unowned_backend',
                    ready=False, connected=False, busy=False, worker_process_count=0,
                    backend_status=current['status'])
    family = [] if record.get('status') == 'stopped' else worker_family(record)
    owned = backend_owned(record)
    if not owned:
        if family:
            raise Refuse('backend_ownership_lost')
        current = backend.status()
        return dict(status='stopped' if current['status'] in ('stopped', 'exited') else 'unowned_backend',
                    ready=False, connected=False, busy=bool(current.get('busy')),
                    worker_process_count=0, backend_status=current['status'])
    current = backend.status()
    if not family:
        phase = 'stopped' if current['status'] in ('stopped', 'exited') else 'backend_ready' if current['ready'] else 'backend_starting'
        return dict(status=phase, ready=False, connected=False, busy=bool(current.get('busy')),
                    worker_process_count=0, backend_status=current['status'])
    record['worker']['processes'] = [worker_identity(process) for process in family]
    try:
        state = checked_worker_state(record, family)
    except Refuse:
        atomic_json(RUNTIME, record)
        return dict(status='worker_state_unavailable', ready=False, connected=False,
                    busy=bool(current.get('busy')), worker_process_count=len(family),
                    backend_status=current['status'], error_code='worker_state_unavailable_or_stale')
    record['worker']['instance_id'] = state['instance_id']
    atomic_json(RUNTIME, record)
    ready = bool(current['ready'] and state['backend_status'] == 'ready' and state['connected']
                 and state['phase'] in ('ready', 'busy'))
    return dict(status=state['phase'], ready=ready, connected=state['connected'],
                busy=bool(current.get('busy') or state['backend_busy'] or state['active_job']),
                worker_process_count=len(family), backend_status=current['status'],
                error_code=state['error_code'])


def status():
    with manager_lock():
        return snapshot_locked(read_runtime())


def _wait_backend_ready(record, deadline):
    while True:
        if not backend_owned(record):
            raise Refuse('backend_ownership_lost')
        state = backend.status()
        if state['ready']:
            return True
        if state['status'] in ('stopped', 'exited'):
            raise Refuse('backend_exited_during_start')
        if time.monotonic() >= deadline:
            return False
        time.sleep(.5)


def _spawn_worker(record):
    # Old stop requests are harmless because the worker compares its fresh UUID.
    logs = ROOT/'worker-logs'
    logs.mkdir(parents=True, exist_ok=True)
    with (logs/f'{time.time_ns()}-{uuid4().hex[:8]}.log').open('xb') as log:
        process = subprocess.Popen(worker_command(), cwd=PROJECT, env=worker_environment(),
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    record['worker'] = dict(started_at=time.time(), instance_id=None,
                            processes=[worker_identity(psutil.Process(process.pid))])
    record['status'] = 'starting_worker'
    atomic_json(RUNTIME, record)


def _wait_worker_ready(record, deadline):
    while True:
        state = snapshot_locked(record)
        if state['ready'] or state['worker_process_count'] == 0 or time.monotonic() >= deadline:
            return state
        time.sleep(.5)


def start(wait_seconds=120):
    deadline = time.monotonic()+wait_seconds
    with manager_lock():
        required = [PROJECT/'.venv/Scripts/python.exe', PROJECT/'notebook_vlm/worker.py', ROOT/'worker-token.txt']
        if not all(path.is_file() for path in required):
            raise Refuse('worker_not_prepared')
        record = read_runtime()
        if record and record.get('status') == 'stopping':
            raise Refuse('group_is_draining')
        if record and record.get('status') != 'stopped' and worker_family(record):
            return _wait_worker_ready(record, deadline)
        # A previous partial start may be resumed only with the exact backend run.
        resume = bool(record and record.get('status') != 'stopped' and backend_owned(record)
                      and backend.status()['status'] not in ('stopped', 'exited'))
        if not resume:
            archive_runtime(record)
            record = dict(schema=1, group_id=str(uuid4()), status='starting_backend', started_at=time.time(),
                          backend_run_id=None, worker=None)
            atomic_json(RUNTIME, record)
            # This check and exclusive start are inside the T079 manager's lock;
            # an independently started T079 server is never adopted.
            backend.start('torch280', 0, exclusive_new=True)
            current = backend.read_runtime()
            record['backend_run_id'] = current['run_id']
            atomic_json(RUNTIME, record)
        if not _wait_backend_ready(record, deadline):
            return snapshot_locked(record)
        _spawn_worker(record)
        return _wait_worker_ready(record, deadline)


def stop(wait_seconds=120):
    deadline = time.monotonic()+wait_seconds
    with manager_lock():
        record = read_runtime()
        if record is None:
            return snapshot_locked(None)
        family = worker_family(record)
        if family:
            state = checked_worker_state(record, family)
            record['worker']['instance_id'] = state['instance_id']
            record['worker']['processes'] = [worker_identity(process) for process in family]
            record['status'] = 'stopping'
            atomic_json(RUNTIME, record)
            atomic_json(STOP, dict(instance_id=state['instance_id']))
            while worker_family(record):
                if time.monotonic() >= deadline:
                    raise Refuse('worker_drain_timeout_no_force_stop')
                time.sleep(.2)
        if not backend_owned(record):
            raise Refuse('backend_ownership_lost_no_stop')
        # The worker has exited after draining, so it cannot accept new PC jobs.
        # Direct local requests can still make the backend busy; T079 stop refuses
        # loading/busy/unreachable/unknown processes and rechecks health itself.
        backend.stop(expected_run_id=record['backend_run_id'])
        record.update(status='stopped', stopped_at=time.time(), worker=None)
        atomic_json(RUNTIME, record)
        return dict(status='stopped', ready=False, connected=False, busy=False, worker_process_count=0,
                    backend_status='stopped')


def exception_code(error):
    value = str(error)
    if isinstance(error, (Refuse, backend.Refuse)) and value in SAFE_ERROR_CODES:
        return value
    return type(error).__name__


def result_error_code(result, exception=None):
    if exception is not None:
        return exception
    value = result.get('error_code')
    return value if isinstance(value, str) and value in SAFE_ERROR_CODES else None if value in (None, '') else 'unknown_error'


def known_status(value, default=None):
    return value if isinstance(value, str) and value in RESULT_STATUSES else default


def append_attempt(action, result, exit_code, *, exception=None):
    # Only final scalar status is persisted. Never serialize the full snapshot,
    # process identities, URLs, request data, exception messages or credentials.
    data = dict(time=time.time(), action=action, exit=exit_code,
                status=known_status(result.get('status'), 'unknown'),
                ready=result.get('ready') if type(result.get('ready')) is bool else None,
                connected=result.get('connected') if type(result.get('connected')) is bool else None,
                busy=result.get('busy') if type(result.get('busy')) is bool else None,
                backend_status=known_status(result.get('backend_status')),
                error_code=result_error_code(result, exception))
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/'launcher-attempts.jsonl').open('a', encoding='utf-8') as output:
        output.write(json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False)+'\n')


def human_result(action, result, *, exception=None):
    status = known_status(result.get('status'), 'unknown')
    code = result_error_code(result, exception)
    if result.get('ready') is True and result.get('connected') is True:
        message = '노트북 서버 준비 완료 · PC 연결됨'
        if result.get('busy') is True:
            message += ' · 분석 중'
    elif (status in ('connecting', 'backoff') and result.get('backend_status') == 'ready'
          and result.get('connected') is False):
        message = '모델 준비 완료 · PC 연결 대기'
    elif status == 'stopped':
        message = '노트북 서버 꺼짐'
    elif status == 'backend_starting':
        message = '노트북 모델 준비 중'
    elif status == 'backend_ready':
        message = '모델 준비 완료 · 연결 프로세스 확인 필요'
    elif status == 'draining' or code == 'group_is_draining':
        message = '진행 중인 작업 종료 대기'
    elif status in ('starting', 'connecting', 'backoff', 'worker_state_unavailable'):
        message = '노트북 서버 상태 확인 대기'
    else:
        message = '노트북 서버 '+{'start':'시작', 'stop':'종료', 'status':'상태'}[action]+' 확인 실패'
    codes = status + (', '+code if code else '')
    return message+' ['+codes+']'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'stop', 'status'))
    parser.add_argument('--wait-seconds', type=float, default=120)
    parser.add_argument('--human', action='store_true')
    args = parser.parse_args(argv)
    if not math.isfinite(args.wait_seconds) or not 0 <= args.wait_seconds <= 300:
        parser.error('--wait-seconds must be between 0 and 300')
    if args.human and args.action in ('start', 'stop'):
        print('노트북 서버 상태 확인 중 [checking]' if args.action == 'start'
              else '노트북 서버 종료 확인 중 [stopping]', flush=True)
    error = None
    try:
        result = start(args.wait_seconds) if args.action == 'start' else stop(args.wait_seconds) if args.action == 'stop' else status()
        exit_code = 2 if args.action == 'start' and not result['ready'] else 0
    except Exception as exc:
        error = exception_code(exc)
        result = dict(status='refused', ready=False, error_code=error)
        exit_code = 1
    print(human_result(args.action, result, exception=error) if args.human
          else json.dumps(result, ensure_ascii=False), flush=True)
    try:
        append_attempt(args.action, result, exit_code, exception=error)
    except Exception as exc:
        diagnostic = type(exc).__name__
        print('실행 기록 저장 실패 ['+diagnostic+']' if args.human else
              json.dumps(dict(diagnostic='attempt_journal_failed', error_code=diagnostic)),
              file=sys.stderr, flush=True)
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
