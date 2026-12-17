"""Keep the existing PC's private API/GPU services running. No client SSH tunnel."""
import os
import json
from pathlib import Path
import subprocess
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
STOP_FILE = ROOT / 'outputs/public-service/stop.requested'
HOST_STATE = ROOT / 'outputs/public-service/host.state.json'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def vlm_mode(environ=None):
    value = (os.environ if environ is None else environ).get('MINDMATE_VLM_MODE', 'local')
    if not isinstance(value, str) or value.strip().lower() not in ('local', 'worker'):
        raise ValueError('MINDMATE_VLM_MODE must be local or worker.')
    return value.strip().lower()


def service_cycle(mode, start, ready):
    """Worker mode never probes or starts the local VLM, including on failure."""
    if mode not in ('local', 'worker'):
        raise ValueError('MINDMATE_VLM_MODE must be local or worker.')
    start('wsl', ['wsl.exe','-d','Ubuntu-22.04','--exec','/bin/bash','-c',
                  'exec -a mindmate-wsl-keepalive /bin/sleep infinity'])
    if not ready('http://127.0.0.1:8000/health'):
        start('api', [str(ROOT/'.venv/Scripts/python.exe'),'-m','uvicorn','server.main:app',
                      '--host','127.0.0.1','--port','8000','--no-access-log',
                      '--ws-max-size','1048576','--workers','1'])
    if mode == 'local':
        token_file = ROOT/'outputs/vlm/token.txt'
        if token_file.exists():
            token = token_file.read_text().strip()
            if not ready('http://127.0.0.1:18767/health', {'Authorization':'Bearer '+token}):
                start('vlm', [str(ROOT/'outputs/vlm-env/Scripts/python.exe'),'-m','proactive.vlm_server',
                              '--port','18767','--preload'])


def stop_requested():
    return STOP_FILE.exists()


def main():
    if stop_requested():
        return
    import msvcrt
    from dotenv import load_dotenv
    os.chdir(ROOT)
    load_dotenv(ROOT/'.env', override=True)
    try:
        mode = vlm_mode()
    except ValueError as exc:
        print('[ERROR] ' + str(exc), flush=True)
        return 1
    state = ROOT/'outputs/public-service'
    state.mkdir(parents=True, exist_ok=True)
    guard = (state/'host.lock').open('a+b')
    guard.seek(0)
    try:
        msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        guard.close()
        return
    # Keep WSL alive; its systemd unit owns/restarts TTS. This is server-local, not SSH.
    children = {}
    logfiles = {}
    def start(name, command):
        if stop_requested():
            return
        if name in children and children[name].poll() is None:
            return
        log = (state/(name+'.log')).open('ab', buffering=0)
        if name in logfiles:
            logfiles[name].close()
        logfiles[name] = log
        children[name] = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=log,
                                          creationflags=HIDDEN)

    def ready(url, headers=None):
        try:
            with urlopen(Request(url, headers=headers or {}), timeout=3) as response:
                return response.status == 200
        except Exception:
            return False

    try:
        HOST_STATE.write_text(json.dumps(dict(pid=os.getpid(), vlm_mode=mode)), encoding='utf-8')
        print('PC supervisor: API and WSL voice; VLM=' + mode, flush=True)
        while not stop_requested():
            service_cycle(mode, start, ready)
            for _ in range(15):
                if stop_requested():
                    break
                time.sleep(1)
    finally:
        for child in children.values():
            if child.poll() is None:
                subprocess.run(['taskkill.exe', '/PID', str(child.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=HIDDEN, timeout=10)
        for log in logfiles.values():
            log.close()
        HOST_STATE.unlink(missing_ok=True)
        guard.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
