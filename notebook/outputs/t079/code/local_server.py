"""T079 isolated VLM launcher. Fixed loopback binding; no product configuration."""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys

HOST = '127.0.0.1'
PORT = 18770
SNAPSHOT_MODULES = frozenset({
    '__init__.py', 'benchmark_protocol.py', 'intent_protocol.py',
    'vlm_benchmark.py', 'vlm_benchmark_routes.py', 'vlm_server.py',
    'ysi_intent.py', 'ysi_score.py',
})


def read_token(path):
    token = Path(path).read_text(encoding='ascii').strip()
    if len(token) < 32 or len(token) > 512 or any(c.isspace() for c in token):
        raise ValueError('invalid_local_token')
    return token


def verify_snapshot_files(source_root):
    source = Path(source_root).resolve()
    manifest = json.loads((source.parent/'manifest.json').read_text('utf-8'))
    files = {name: entry for name, entry in manifest.items()
             if name.startswith('snapshot/proactive/') and name.endswith('.py')}
    expected = {'snapshot/proactive/'+name for name in SNAPSHOT_MODULES}
    if set(files) != expected:
        raise ValueError('snapshot_member_set')
    for name, entry in files.items():
        path = (source.parent/name).resolve()
        if not path.is_relative_to(source):
            raise ValueError('snapshot_path_boundary')
        data = path.read_bytes()
        if len(data) != entry['bytes'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('snapshot_hash_mismatch')
    actual = {path.relative_to(source/'proactive').as_posix()
              for path in (source/'proactive').rglob('*.py')}
    if actual != SNAPSHOT_MODULES:
        raise ValueError('snapshot_member_set')
    return source


def verified_snapshot(source_root):
    source = verify_snapshot_files(source_root)
    for name, module in tuple(sys.modules.items()):
        if name == 'proactive' or name.startswith('proactive.'):
            origin = getattr(module, '__file__', None)
            if not origin or not Path(origin).resolve().is_relative_to(source):
                raise ValueError('another_proactive_already_imported')
    sys.path.insert(0, str(source))
    server = importlib.import_module('proactive.vlm_server')
    if not Path(server.__file__).resolve().is_relative_to(source):
        raise ValueError('unexpected_server_source')
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--token-file', type=Path, required=True)
    args = parser.parse_args(argv)
    token = read_token(args.token_file)
    server = verified_snapshot(args.source_root)
    backend = server.QwenBackend(str(args.model.resolve()))
    backend.load()
    app = server.create_app(token, backend)
    print(json.dumps(dict(event='preloaded', host=HOST, port=PORT)), flush=True)
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT, access_log=False)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
