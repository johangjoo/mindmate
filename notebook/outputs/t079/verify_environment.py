from pathlib import Path
import hashlib, importlib, importlib.metadata, json, sys

root=Path(__file__).resolve().parent
overlay='--torch280' in sys.argv
expected={line.split('==')[0]:line.split('==')[1] for line in (root/'kit/baseline-requirements.txt').read_text().splitlines() if '==' in line}
if overlay:expected.update(torch='2.8.0+cu128',torchvision='0.23.0+cu128')
versions={name:importlib.metadata.version(name) for name in expected}
mismatch={name:[version,versions[name]] for name,version in expected.items() if versions[name]!=version}
assert not mismatch,mismatch
modules={name:importlib.import_module(name) for name in ['torch','torchvision','transformers','bitsandbytes','accelerate']}
origins={name:str(Path(module.__file__).resolve().relative_to(root)) for name,module in modules.items()}
for name,origin in origins.items():
    required='torch280-overlay' if overlay and name in ('torch','torchvision') else 'venv'
    assert Path(origin).parts[0]==required,(name,origin)
torch=modules['torch']
assert torch.cuda.is_available()
report={'label':'torch280-overlay' if overlay else 'baseline','python':sys.version.split()[0],
        'versions':versions,'origins':origins,'cuda':torch.version.cuda,'compiled_arches':torch.cuda.get_arch_list(),
        'gpu':torch.cuda.get_device_name(0),'vram_bytes':torch.cuda.get_device_properties(0).total_memory,
        'threads':torch.get_num_threads(),'interop_threads':torch.get_num_interop_threads(),
        'requirements_sha256':hashlib.sha256((root/'kit/baseline-requirements.txt').read_bytes()).hexdigest()}
(root/('environment-torch280.json' if overlay else 'environment-baseline.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
