from pathlib import Path
import json, os, secrets, subprocess, sys, time

root=Path(__file__).resolve().parent
py=root/'venv/Scripts/python.exe'
token=root/'local-token.txt'
if not token.exists():
    with token.open('x',encoding='ascii') as f:f.write(secrets.token_urlsafe(48))
commands=[
    [str(py),'-m','pip','install','--disable-pip-version-check','torch==2.9.1+cu128','torchvision==0.24.1+cu128','--index-url','https://download.pytorch.org/whl/cu128'],
    [str(py),'-m','pip','install','--disable-pip-version-check','-r',str(root/'kit/baseline-requirements.txt')],
    [str(py),'-m','pip','check'],
]
status={'stage':'install','started_at':time.time(),'completed_steps':0}
for i,cmd in enumerate(commands):
    (root/'prepare-status.json').write_text(json.dumps(status),encoding='utf-8')
    with (root/f'install-{i+1}.log').open('w',encoding='utf-8') as log:
        result=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        status.update(stage='failed',step=i+1,exit_code=result.returncode)
        (root/'prepare-status.json').write_text(json.dumps(status),encoding='utf-8')
        sys.exit(result.returncode)
    status['completed_steps']=i+1
status.update(stage='complete',ended_at=time.time())
(root/'prepare-status.json').write_text(json.dumps(status),encoding='utf-8')
