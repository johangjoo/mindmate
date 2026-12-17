"""Start/reuse the local server and open Edge as an app window."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:18768'


def ready():
    try:
        with urlopen(URL+'/health',timeout=1) as response:
            return json.load(response).get('app') == 'mindmate-pc-test-desk'
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-window',action='store_true')
    args = parser.parse_args()
    if not (ROOT/'pc_test_app/dist/index.html').is_file():
        raise SystemExit('Run npm install and npm run build in pc_test_app first.')
    if not ready():
        output = ROOT/'outputs/pc-test-app'
        output.mkdir(parents=True,exist_ok=True)
        with (output/'server.stderr.log').open('ab') as stderr:
            process = subprocess.Popen([sys.executable,'-u','-m','pc_test_app.server'],cwd=ROOT,
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=stderr,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        (output/'server.pid').write_text(str(process.pid),encoding='utf-8')
        deadline = time.monotonic()+30
        while not ready():
            if process.poll() is not None or time.monotonic()>deadline:
                if process.poll() is None:
                    process.terminate()
                raise SystemExit('Could not start the PC test desk. Check outputs/pc-test-app/server.stderr.log')
            time.sleep(.25)
    if not args.no_window:
        for base in (os.environ.get('ProgramFiles(x86)',''),os.environ.get('ProgramFiles','')):
            edge = Path(base)/'Microsoft/Edge/Application/msedge.exe'
            if edge.is_file():
                subprocess.Popen([str(edge),'--app='+URL,'--window-size=1280,900'],
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                break
        else:
            webbrowser.open(URL)
    print(URL)


if __name__=='__main__':
    main()
