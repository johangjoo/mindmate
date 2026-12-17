"""Start/stop this checkout's Windows services and release unused WSL resources."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

try:
    from .service_host import vlm_mode
except ImportError:  # Direct execution: python tools/service_control.py
    from service_host import vlm_mode

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / 'outputs/public-service'
STOP_FILE = STATE / 'stop.requested'
TASK = 'MindMate Public Services'
DISTRO = 'Ubuntu-22.04'
TTS_UNIT = 'mindmate-qwen-tts.service'
DOCKER = ['docker', '--context', 'desktop-linux']
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def load_settings_mode():
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=True)
    return vlm_mode()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def health_json(url, headers=None):
    """Fixed loopback health only; never print response bodies or credentials."""
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(Request(url, headers=headers or {}), timeout=3) as response:
            if response.status != 200:
                return None
            data = response.read(65537)
            if len(data) > 65536:
                return None
            result = json.loads(data)
            return result if isinstance(result, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


def pc_health():
    api = health_json('http://127.0.0.1:8000/health')
    db = health_json('http://127.0.0.1:8000/health/db') if api else None
    voice = health_json('http://127.0.0.1:18786/health')
    return dict(api=bool(api and api.get('status') == 'ok'),
                db=bool(db and db.get('db') == 'ok'),
                voice=bool(voice and voice.get('status') == 'ready' and
                           voice.get('loaded_model') == 'qwen-1.7b' and voice.get('warmed') is True))


def wait_for_pc_ready(timeout=180):
    deadline = time.monotonic() + timeout
    while True:
        state = pc_health()
        if all(state.values()):
            return state
        if time.monotonic() >= deadline:
            missing = ', '.join(name for name, ready in state.items() if not ready)
            raise RuntimeError('PC startup timed out waiting for: ' + missing + '. See outputs/public-service/.')
        time.sleep(2)


def worker_health():
    token_file = Path(os.getenv('MINDMATE_VLM_WORKER_TOKEN_FILE', 'outputs/vlm-worker/token.txt'))
    if not token_file.is_absolute():
        token_file = ROOT / token_file
    try:
        token = token_file.read_text(encoding='utf-8').strip()
        if len(token) < 24:
            raise ValueError('invalid token')
    except (OSError, ValueError):
        return dict(status='not_configured', connected=False, busy=False)
    data = health_json('http://127.0.0.1:8000/internal/vlm/worker/health', {'Authorization': 'Bearer '+token})
    if not data or data.get('status') not in ('ready', 'not_loaded', 'unavailable'):
        return dict(status='unavailable', connected=False, busy=False)
    return dict(status=data['status'], connected=data.get('connected') is True, busy=data.get('busy') is True)


def host_runtime_mode():
    base = str(ROOT / 'tools/service_host.py').lower().replace('/', '\\')
    hosts = [p for p in owned_processes(processes()) if re.search(
        r'(?:^|[\s"])' + re.escape(base) + r'(?:[\s"]|$)',
        (p.get('CommandLine') or '').lower().replace('/', '\\'))]
    if not hosts:
        return None
    try:
        data = json.loads((STATE / 'host.state.json').read_text(encoding='utf-8'))
        if data.get('pid') in {p['ProcessId'] for p in hosts} and data.get('vlm_mode') in ('local','worker'):
            return data['vlm_mode']
    except (OSError, ValueError, AttributeError):
        pass
    return 'unknown'


def require_matching_host(mode):
    current = host_runtime_mode()
    if current is not None and current != mode:
        raise RuntimeError('An existing PC supervisor uses a different or unknown VLM mode. '
                           'Run stop_pc_server.cmd, then start_pc_server.cmd to apply the configuration.')


def print_status(mode, core):
    print('PC services: API / PostgreSQL / Qwen3-TTS 1.7B. VLM mode: ' + mode)
    for name in ('api','db','voice'):
        print(name.upper() + ': ' + ('ready' if core[name] else 'unavailable'))
    if mode == 'worker':
        worker = worker_health()
        if worker['connected'] and worker['status'] == 'ready':
            print('Notebook VLM: ready' + (' (busy)' if worker['busy'] else ''))
        elif worker['connected']:
            print('Notebook VLM: connected, model not ready. Check the notebook launcher.')
        elif worker['status'] == 'not_configured':
            print('Notebook VLM: PC worker authentication is not configured.')
        else:
            print('Notebook VLM: disconnected. Start the VLM server on the notebook separately.')
        print('PC will not start a local VLM fallback.')
    else:
        print('Local VLM: configured for this PC (18767); model loading may take time.')


def status():
    mode = load_settings_mode()
    core = pc_health()
    print_status(mode, core)
    active_mode = host_runtime_mode()
    print('Supervisor: ' + ('not running' if active_mode is None else 'VLM mode ' + active_mode))
    if active_mode not in (None, mode):
        print('Supervisor mode differs from configuration; stop and start the PC server to apply it.')
        return 1
    return 0 if all(core.values()) else 1


def run(args, timeout=30, required=True):
    result = subprocess.run(args, cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, creationflags=HIDDEN)
    def decode(data):
        # Redirected wsl --list uses UTF-16LE; most other commands use UTF-8.
        return data.decode('utf-16le' if b'\0' in data else 'utf-8', errors='replace').strip('\ufeff\r\n ')
    result.stdout, result.stderr = decode(result.stdout), decode(result.stderr)
    if required and result.returncode:
        raise RuntimeError(f'{args[0]} failed ({result.returncode}): {result.stderr or result.stdout}')
    return result


def powershell(script):
    return run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                "$ErrorActionPreference='Stop'; " + script])


def processes():
    text = powershell('Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine,CreationDate | ConvertTo-Json -Compress').stdout
    rows = json.loads(text or '[]')
    return rows if isinstance(rows, list) else [rows]


def owned_processes(rows, root=ROOT):
    """Use checkout executables, then descendants (venv creates a second Python)."""
    base = str(root).lower().replace('/', '\\')
    found = set()
    for p in rows:
        command = (p.get('CommandLine') or '').lower().replace('/', '\\')
        venv = any(command.startswith(prefix) for path in (
            base + '\\.venv\\scripts\\python.exe',
            base + '\\.venv\\scripts\\pythonw.exe',
            base + '\\outputs\\vlm-env\\scripts\\python.exe',
        ) for prefix in ('"' + path + '" ', path + ' '))
        host = re.search(r'(?:^|[\s"])' + re.escape(base + '\\tools\\service_host.py') + r'(?:[\s"]|$)', command)
        module = re.search(r'\s-m\s+(?:uvicorn\s+server\.main:app|proactive\.vlm_server)(?:\s|$)', command)
        if venv and (host or module):
            found.add(p['ProcessId'])
    changed = True
    while changed:
        previous = len(found)
        found.update(p['ProcessId'] for p in rows if p['ParentProcessId'] in found)
        changed = len(found) != previous
    return [p for p in rows if p['ProcessId'] in found]


def stop_processes(candidates):
    # Snapshot descendants before stopping the scheduled task, which can orphan
    # the actual Python interpreter. Recheck PID identity before termination.
    remaining = {p['ProcessId']: p for p in processes()}
    for old in candidates:
        current = remaining.get(old['ProcessId'])
        if not current or any(current.get(k) != old.get(k) for k in ('CreationDate', 'CommandLine')):
            continue
        run(['taskkill.exe', '/PID', str(old['ProcessId']), '/T', '/F'], required=False)
        remaining = {p['ProcessId']: p for p in processes()}
    if any(p['ProcessId'] in remaining and remaining[p['ProcessId']].get('CreationDate') == p.get('CreationDate') for p in candidates):
        raise RuntimeError('Some MindMate processes could not be stopped.')


def running_distros():
    return set(run(['wsl.exe', '--list', '--running', '--quiet']).stdout.splitlines()) - {''}


def wsl(*args, timeout=40, required=True):
    return run(['wsl.exe', '-d', DISTRO, '-u', 'root', '--exec', *args], timeout, required)


def require_voice_unit_disabled(unit):
    # VoxCPM2 shares Qwen's port. CosyVoice can pull VoxCPM2 in via WantedBy.
    result = wsl('systemctl', 'show', unit,
                 '--property=LoadState,ActiveState,UnitFileState', required=False)
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    if (result.returncode in (0, 4) and fields.get('LoadState') == 'not-found'
            and fields.get('ActiveState') == 'inactive'):
        return
    if result.returncode or not fields.get('ActiveState') or not fields.get('UnitFileState'):
        raise RuntimeError(f'Could not check {unit} before starting Qwen3-TTS 1.7B.')
    if (fields['ActiveState'] not in ('inactive', 'failed')
            or fields['UnitFileState'] not in ('disabled', 'masked')):
        raise RuntimeError(f'Stop and disable {unit} before starting Qwen3-TTS 1.7B on port 18786.')


def stop_docker():
    """Never use a selected remote context or stop another project's container."""
    engine = run(DOCKER + ['info', '--format', '{{.ServerVersion}}'], required=False)
    if engine.returncode:
        print('Docker Engine is already stopped or unavailable; no Docker shutdown requested.')
        return
    run(DOCKER + ['compose', '-f', str(ROOT / 'docker-compose.postgres.yml'), 'stop'], timeout=45)
    containers = run(DOCKER + ['ps', '--format', '{{.Names}}']).stdout
    if containers:
        print('Docker kept running: other containers are active: ' + containers.replace('\n', ', '))
        return
    run(['docker', 'desktop', 'stop', '--timeout', '45'], timeout=50)
    print('Docker Desktop stopped. Database volume preserved.')


def release_wsl(wait_seconds=25):
    # Let WSL close when its client/keepalive handles close. Do not force-stop
    # unrelated Linux shells, background work, or another distribution.
    deadline = time.monotonic() + wait_seconds
    active = running_distros()
    while active and time.monotonic() < deadline:
        time.sleep(2)
        active = running_distros()
    if active:
        print('WSL still has an active distribution: ' + ', '.join(sorted(active)))
        print('No active distribution was force-closed. Check remaining WSL work if VmmemWSL persists.')
    else:
        run(['wsl.exe', '--shutdown'])
        print('WSL stopped. VmmemWSL memory is being released.')


def stop():
    STATE.mkdir(parents=True, exist_ok=True)
    STOP_FILE.touch()  # FIRST: persists through task retries, login and reboot.
    errors = []

    def attempt(label, fn):
        print(label, flush=True)
        try:
            fn()
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
            errors.append(str(exc))
            print('[ERROR] ' + str(exc), flush=True)

    def stop_host():
        candidates = owned_processes(processes())
        try:
            powershell(f"$t=Get-ScheduledTask -TaskName '{TASK}' -ErrorAction SilentlyContinue; if($t) {{ Stop-ScheduledTask -InputObject $t }}")
        finally:
            stop_processes(candidates)
            stop_processes(owned_processes(processes()))

    def stop_tts():
        if DISTRO not in running_distros():
            print('WSL TTS is already stopped; Ubuntu was not started.')
            return
        # Boot recovery resumes only when the PC server launcher enables it again.
        wsl('systemctl', 'disable', '--now', TTS_UNIT)
        wsl('pkill', '-f', '^mindmate-wsl-keepalive infinity$', required=False)

    attempt('[1/4] Stopping automatic recovery, API and VLM...', stop_host)
    attempt('[2/4] Stopping WSL TTS...', stop_tts)
    attempt('[3/4] Stopping PostgreSQL and unused Docker Desktop...', stop_docker)
    attempt('[4/4] Releasing unused WSL memory...', release_wsl)
    if errors:
        print('Shutdown incomplete. See errors above. Run stop_pc_server.cmd again after resolving them.')
        return 1
    print('PC services stopped. Run start_pc_server.cmd to start again.')
    print('A notebook VLM worker is independent; stop it with the notebook launcher if needed.')
    return 0


def start_postgres():
    if run(DOCKER + ['info', '--format', '{{.ServerVersion}}'], required=False).returncode:
        subprocess.Popen([r'C:\Program Files\Docker\Docker\Docker Desktop.exe'], creationflags=HIDDEN)
        deadline = time.monotonic() + 120
        while run(DOCKER + ['info', '--format', '{{.ServerVersion}}'], required=False).returncode:
            if time.monotonic() >= deadline:
                raise RuntimeError('Docker did not become ready within 120 seconds.')
            time.sleep(2)
    compose = DOCKER + ['compose', '-f', str(ROOT / 'docker-compose.postgres.yml')]
    existing = run(compose + ['ps', '--all', '--quiet', 'postgres']).stdout.strip()
    if not existing:
        raise RuntimeError('No existing MindMate PostgreSQL container was found. '
                           'Create or restore it deliberately with the intended database volume first. '
                           'This launcher does not create or recreate database containers.')
    run(compose + ['start', 'postgres'], timeout=60)


def start():
    mode = load_settings_mode()  # Validate before Docker/WSL or service changes.
    require_matching_host(mode)
    for unit in ('mindmate-voxcpm-tts.service', 'mindmate-tts.service'):
        require_voice_unit_disabled(unit)
    print('[1/3] Starting Docker and the existing PostgreSQL container...', flush=True)
    start_postgres()
    STATE.mkdir(parents=True, exist_ok=True)
    STOP_FILE.unlink(missing_ok=True)
    try:
        print('[2/3] Starting Qwen3-TTS 1.7B (18786)...', flush=True)
        # Older installations use WantedBy=mindmate-tts.service. Link Qwen
        # to WSL boot directly so it can also start with CosyVoice disabled.
        wsl('systemctl', 'add-wants', 'multi-user.target', TTS_UNIT)
        wsl('systemctl', 'start', TTS_UNIT, timeout=60)
        print('[3/3] Starting API (8000)' + (' and local VLM (18767)...' if mode == 'local' else '; VLM runs on the notebook...'), flush=True)
        # Also works if the optional login task is disabled/missing. The host lock
        # prevents duplicate supervisors; no configuration of the task is changed.
        with (STATE / 'host.log').open('ab', buffering=0) as log:
            subprocess.Popen([str(ROOT / '.venv/Scripts/pythonw.exe'), str(ROOT / 'tools/service_host.py')],
                             cwd=ROOT, stdout=log, stderr=log, creationflags=HIDDEN)
        print('Waiting for PC API, PostgreSQL and Qwen3-TTS 1.7B warm-up...', flush=True)
        core = wait_for_pc_ready()
    except Exception:
        STOP_FILE.touch()
        raise
    print_status(mode, core)
    print('PC startup complete. Logs: outputs/public-service/.')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'stop', 'status'))
    args = parser.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    import msvcrt
    with (STATE / 'control.lock').open('a+b') as guard:
        guard.seek(0)
        try:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print('[ERROR] Another MindMate start/stop is in progress.')
            return 1
        try:
            return {'start': start, 'stop': stop, 'status': status}[args.action]()
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
            print('[ERROR] ' + str(exc))
            return 1


if __name__ == '__main__':
    raise SystemExit(main())
