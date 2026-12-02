from pathlib import Path
import csv, io, json, os, subprocess, sys, time

root=Path(__file__).resolve().parent
profile='--profile' in sys.argv
torch280='--torch280' in sys.argv
label=('direct-torch280' if torch280 else 'direct-baseline')+('-profile' if profile else '')
result=root/'results'/f'{label}.json'
result.parent.mkdir(parents=True, exist_ok=True)
if result.exists():raise SystemExit('Refusing to overwrite result')
cmd=[str(root/'venv/Scripts/python.exe'),'-B',str(root/'kit/code/profile_backend.py'),
     '--source-root',str(root/'kit/snapshot'),'--model',str(root/'model'),
     '--fixture-dir',str(root/'kit/fixtures'),'--output',str(result),
     '--variant','v2_legacy','--repeat','1' if profile else '3']
if profile:cmd.append('--profile')
samples=[]
started=time.time()
env=dict(os.environ,PYTHONUTF8='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
if torch280:env['PYTHONPATH']=str(root/'torch280-overlay')
with (root/'results'/f'{label}.log').open('w',encoding='utf-8') as log:
    proc=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,env=env,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    (root/f'{label}.pid').write_text(str(proc.pid),encoding='ascii')
    while proc.poll() is None:
        sample={'timestamp':time.time(),'elapsed_s':time.time()-started}
        check=subprocess.run(['nvidia-smi','--query-gpu=memory.used,utilization.gpu,power.draw,clocks.current.sm,temperature.gpu,pstate',
                              '--format=csv,noheader,nounits'],capture_output=True,text=True,
                              creationflags=subprocess.CREATE_NO_WINDOW,timeout=8)
        if check.returncode==0:
            values=next(csv.reader(io.StringIO(check.stdout)))
            for key,value in zip(['memory_mib','utilization_percent','power_w','clock_mhz','temperature_c','pstate'],values):
                try:sample[key]=float(value.strip())
                except ValueError:sample[key]=value.strip()
        samples.append(sample)
        time.sleep(1)
    exit_code=proc.returncode
(root/'results'/f'{label}-gpu.json').write_text(json.dumps({'exit_code':exit_code,'samples':samples},indent=2),encoding='utf-8')
print(json.dumps({'label':label,'exit_code':exit_code,'wall_s':time.time()-started}))
sys.exit(exit_code)
