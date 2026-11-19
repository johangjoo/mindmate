"""Verify exact source hashes without importing GPU/server packages."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def verify():
    manifest = json.loads((ROOT / 'MANIFEST.json').read_text(encoding='utf-8'))
    for item in manifest['files']:
        path = (ROOT / item['path']).resolve()
        if not path.is_relative_to(ROOT) or hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Snapshot mismatch: ' + item['path'])
    print(f"Verified {len(manifest['files'])} source files")


if __name__ == '__main__':
    verify()
