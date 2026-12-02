"""Manual T079 VLM process manager; never starts the notebook app or camera."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

import psutil

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT/'local-server-runtime.json'
HOST, PORT = '127.0.0.1', 18770


class Refuse(RuntimeError):
    pass


def command(environment):
    if environment not in ('baseline', 'torch280'):
        raise Refuse('invalid_environment')
    return [str(ROOT/'venv/Scripts/python.exe'), '-B', str(ROOT/'code/local_server.py'),
            '--source-root', str(ROOT/'kit/snapshot'), '--model', str(ROOT/'model'),
            '--token-file', str(ROOT/'local-token.txt')]


def process_environment(environment):
    env = dict(os.environ, PYTHONUTF8='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
               HF_HUB_DISABLE_TELEMETRY='1')
    # No inherited Python overlay is allowed to change the named baseline.
    env.pop('PYTHONPATH', None)
    env.pop('PYTHONHOME', None)
    if environment == 'torch280':
        env['PYTHONPATH'] = str(ROOT/'torch280-overlay')
    return env


def command_hash(argv):
    return hashlib.sha256(json.dumps(argv, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def identity(process):
    argv = process.cmdline()
    if argv[1:] != command('baseline')[1:]:
        raise Refuse('process_command_mismatch')
    allowed_exe = {os.path.normcase(str(ROOT/'venv/Scripts/python.exe')),
                   os.path.normcase(str(Path(sys._base_executable).resolve()))}
    if not argv or os.path.normcase(str(Path(argv[0]).resolve())) not in allowed_exe:
        raise Refuse('process_executable_mismatch')
    return dict(pid=process.pid, created_at=process.create_time(),
                cmdline=argv, cmdline_sha256=command_hash(argv))


def verify_identity(process, saved):
    current = identity(process)
    if (current['pid'] != saved['pid']
            or abs(current['created_at']-saved['created_at']) > .00001
            or current['cmdline_sha256'] != saved['cmdline_sha256']):
        raise Refuse('pid_reused_or_identity_changed')
    return current


def normalized_windows_path(value):
    # Windows may expose conhost's argv[0] using the NT object-manager prefix.
    for prefix in ('\\??\\', '\\\\?\\'):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    return os.path.normcase(os.path.normpath(value))


def console_host_exe():
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < size < len(buffer):
        raise Refuse('windows_system_directory_unavailable')
    return normalized_windows_path(str(Path(buffer.value)/'conhost.exe'))


def is_console_host_descendant(process, parent):
    # Call only for psutil children of an already verified owned process.
    # This process is skipped, never adopted or terminated directly.
    argv = process.cmdline()
    if not argv or Path(argv[0]).name.lower() != 'conhost.exe':
        return False
    expected = console_host_exe()
    return (normalized_windows_path(argv[0]) == expected
            and normalized_windows_path(process.exe()) == expected
            and process.create_time() >= parent.create_time())


def owned_family(record, *, strict_children=True):
    owned = {}
    for saved in record.get('processes', []):
        try:
            process = psutil.Process(saved['pid'])
            verify_identity(process, saved)
            owned[process.pid] = process
        except psutil.NoSuchProcess:
            continue
    # Loading torch may briefly spawn compiler or hardware probes. Status may
    # ignore these, but never adopts them; termination remains strict. Saved
    # identities above are always checked, including during status inspection.
    for process in list(owned.values()):
        for child in process.children(recursive=True):
            try:
                if is_console_host_descendant(child, process):
                    continue
                identity(child)
                if child.create_time() < process.create_time():
                    raise Refuse('unexpected_child_creation')
            except psutil.NoSuchProcess:
                # The enumerated child already exited; there is nothing to own.
                continue
            except (Refuse, psutil.AccessDenied):
                if strict_children:
                    raise
                continue
            owned[child.pid] = child
    return list(owned.values())


def listeners():
    return [connection for connection in psutil.net_connections(kind='tcp')
            if connection.status == psutil.CONN_LISTEN and connection.laddr.port == PORT]


def listener_is_owned(processes):
    current = listeners()
    ids = {process.pid for process in processes}
    return bool(current) and all(connection.pid in ids and connection.laddr.ip == HOST
                                 for connection in current)


def require_port_free():
    if listeners():
        raise Refuse('port_occupied')
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((HOST, PORT))
    except OSError:
        raise Refuse('port_unavailable') from None


def token():
    value = (ROOT/'local-token.txt').read_text('ascii').strip()
    if not 32 <= len(value) <= 512 or any(not 33 <= ord(char) <= 126 for char in value):
        raise Refuse('invalid_token_file')
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        raise Refuse('health_redirect_refused')


def health():
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(f'http://{HOST}:{PORT}/health', headers={'Authorization': 'Bearer '+token()})
    try:
        with opener.open(request, timeout=3) as response:
            raw = response.read(8193)
        if len(raw) > 8192:
            raise Refuse('health_response_size')
        data = json.loads(raw)
        if data.get('status') not in ('ready', 'not_loaded') or type(data.get('busy')) is not bool:
            raise Refuse('invalid_health')
        return data
    except Refuse:
        raise
    except Exception:
        raise Refuse('authenticated_health_unavailable') from None


@contextmanager
def manager_lock():
    # Serialize concurrent clicks without deleting or stealing a live lock.
    import msvcrt
    with (ROOT/'local-manager.lock').open('a+b') as file:
        if file.tell() == 0:
            file.write(b'0')
            file.flush()
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Refuse('another_manager_active') from None
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def read_runtime():
    if not RUNTIME.exists():
        return None
    data = json.loads(RUNTIME.read_text('utf-8'))
    if (data.get('schema') != 1 or data.get('environment') not in ('baseline', 'torch280')
            or not isinstance(data.get('processes'), list)):
        raise Refuse('invalid_runtime_record')
    return data


def write_runtime(data):
    temp = RUNTIME.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n', 'utf-8')
    temp.replace(RUNTIME)


def archive_runtime():
    if RUNTIME.exists():
        folder = ROOT/'runtime-history'
        folder.mkdir(exist_ok=True)
        with (folder/f'{time.time_ns()}-{uuid4().hex[:8]}.json').open('xb') as dest:
            dest.write(RUNTIME.read_bytes())


def status_locked(record):
    if record is None or record.get('status') == 'stopped':
        if listeners():
            raise Refuse('unowned_listener')
        return dict(status='stopped', ready=False, busy=False, process_count=0)
    family = owned_family(record, strict_children=False)
    if not family:
        if listeners():
            raise Refuse('unowned_listener')
        return dict(status='exited', ready=False, busy=False, process_count=0,
                    environment=record['environment'])
    if not listener_is_owned(family):
        if listeners():
            raise Refuse('unowned_listener')
        return dict(status='starting', ready=False, busy=None, process_count=len(family),
                    environment=record['environment'])
    result = health()
    record.update(status='running', processes=[identity(process) for process in family])
    write_runtime(record)
    return dict(status=result['status'], ready=result['status'] == 'ready', busy=result['busy'],
                process_count=len(family), environment=record['environment'])


def status():
    with manager_lock():
        return status_locked(read_runtime())


def start(environment, wait_seconds, *, exclusive_new=False):
    with manager_lock():
        previous = read_runtime()
        if previous and previous.get('status') != 'stopped':
            state = status_locked(previous)
            if state['status'] not in ('exited', 'stopped'):
                if exclusive_new:
                    raise Refuse('existing_server_cannot_be_adopted')
                if previous['environment'] != environment:
                    raise Refuse('different_environment_running')
                return state
        require_port_free()
        token()
        paths = [ROOT/'venv/Scripts/python.exe', ROOT/'code/local_server.py',
                 ROOT/'kit/snapshot/proactive/vlm_server.py', ROOT/'model/config.json']
        if environment == 'torch280':
            paths.append(ROOT/'torch280-overlay/torch/__init__.py')
        if not all(path.is_file() for path in paths):
            raise Refuse('environment_not_prepared')
        archive_runtime()
        run_id = f'{time.time_ns()}-{uuid4().hex[:8]}'
        logs = ROOT/'server-logs'
        logs.mkdir(exist_ok=True)
        with (logs/f'{run_id}.log').open('xb') as log:
            process = subprocess.Popen(command(environment), cwd=ROOT, env=process_environment(environment),
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        saved = identity(psutil.Process(process.pid))
        record = dict(schema=1, status='starting', environment=environment, run_id=run_id,
                      started_at=time.time(), processes=[saved])
        write_runtime(record)
    deadline = time.monotonic()+wait_seconds
    while True:
        state = status()
        if state['ready'] or state['status'] == 'exited' or time.monotonic() >= deadline:
            return state
        time.sleep(.5)


def stop(*, expected_run_id=None):
    with manager_lock():
        record = read_runtime()
        if expected_run_id is not None and (record is None or record.get('run_id') != expected_run_id):
            raise Refuse('backend_run_id_changed_no_stop')
        state = status_locked(record)
        if state['status'] in ('stopped', 'exited'):
            if record:
                record.update(status='stopped', stopped_at=time.time())
                write_runtime(record)
            return dict(status='stopped', ready=False, busy=False, process_count=0)
        if not state['ready'] or state['busy']:
            raise Refuse('server_not_idle_ready')
        family = owned_family(record)
        if not listener_is_owned(family):
            raise Refuse('listener_identity_changed')
        identities = {process.pid: identity(process) for process in family}
        # Recheck immediately before process termination; never force-stop a
        # loading, unreachable, or busy model through this manual helper.
        check = health()
        if check['status'] != 'ready' or check['busy']:
            raise Refuse('server_not_idle_ready')
        for process in reversed(family):
            try:
                verify_identity(process, identities[process.pid])
                process.terminate()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(family, timeout=10)
        if alive:
            record.update(status='stop_incomplete', processes=[identities[process.pid] for process in alive])
            write_runtime(record)
            raise Refuse('owned_process_stop_incomplete')
        if listeners():
            raise Refuse('listener_remains_do_not_force_stop')
        record.update(status='stopped', stopped_at=time.time())
        write_runtime(record)
        return dict(status='stopped', ready=False, busy=False, process_count=0)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'stop', 'status'))
    parser.add_argument('--environment', choices=('baseline', 'torch280'), default='torch280')
    parser.add_argument('--wait-seconds', type=float, default=120)
    parser.add_argument('--exclusive-new', action='store_true')
    args = parser.parse_args(argv)
    if not 0 <= args.wait_seconds <= 300:
        parser.error('--wait-seconds must be between 0 and 300')
    try:
        result = start(args.environment, args.wait_seconds, exclusive_new=args.exclusive_new) if args.action == 'start' else stop() if args.action == 'stop' else status()
        print(json.dumps(result), flush=True)
        return 1 if result['status'] == 'exited' else 0
    except Exception as exc:
        code = str(exc) if isinstance(exc, Refuse) else type(exc).__name__
        print(json.dumps(dict(status='refused', ready=False, error=code)), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
