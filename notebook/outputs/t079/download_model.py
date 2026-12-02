"""Download the pinned public Qwen checkpoint without credentials or package changes."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import os
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
DEST = ROOT / 'model'
REV = 'ebb281ec70b05090aa6165b016eac8ec08e71b17'
REPO = 'Qwen/Qwen3-VL-4B-Instruct'
ALLOWED = {
    'chat_template.json', 'config.json', 'generation_config.json', 'merges.txt',
    'model-00001-of-00002.safetensors', 'model-00002-of-00002.safetensors',
    'model.safetensors.index.json', 'preprocessor_config.json', 'tokenizer.json',
    'tokenizer_config.json', 'video_preprocessor_config.json', 'vocab.json',
}
LOCK = threading.Lock()
START = time.time()
STATE = {'repository': REPO, 'revision': REV, 'status': 'metadata', 'files': {}}

def save_json(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    os.replace(temp, path)

def update(name=None, **values):
    with LOCK:
        target = STATE if name is None else STATE['files'].setdefault(name, {})
        target.update(values)
        STATE['elapsed_s'] = round(time.time() - START, 1)
        STATE['updated_unix_s'] = time.time()
        save_json(ROOT / 'model-download-status.json', STATE)

def verify(path, item):
    if path.stat().st_size != item['size']:
        raise ValueError('File size mismatch: ' + item['rfilename'])
    sha = hashlib.sha256()
    git_sha = hashlib.sha1(b'blob ' + str(item['size']).encode('ascii') + b'\0')
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            sha.update(chunk)
            git_sha.update(chunk)
    digest = sha.hexdigest()
    if item.get('lfs'):
        if digest != item['lfs']['sha256']:
            raise ValueError('LFS SHA256 mismatch: ' + item['rfilename'])
        verified = 'remote_lfs_sha256'
    else:
        if git_sha.hexdigest() != item['blobId']:
            raise ValueError('Git blob SHA1 mismatch: ' + item['rfilename'])
        verified = 'remote_git_blob_sha1'
    return {'bytes': item['size'], 'sha256': digest, 'remote_blob_id': item['blobId'], 'remote_lfs_sha256': item.get('lfs', {}).get('sha256'), 'verified_by': verified}

def download(item):
    name = item['rfilename']
    target = DEST / name
    partial = target.with_suffix(target.suffix + '.part')
    if target.exists():
        result = verify(target, item)
        update(name, status='verified', downloaded_bytes=item['size'], **result)
        return name, result
    url = f'https://huggingface.co/{REPO}/resolve/{REV}/{name}'
    for attempt in range(1, 6):
        offset = partial.stat().st_size if partial.exists() else 0
        if offset == item['size']:
            break
        if offset > item['size']:
            raise ValueError('Partial exceeds expected size: ' + name)
        headers = {'User-Agent': 'MindMate-T079-Pinned-Model-Comparison', 'Accept-Encoding': 'identity'}
        if offset:
            headers['Range'] = f'bytes={offset}-'
        update(name, status='downloading', downloaded_bytes=offset, expected_bytes=item['size'], attempt=attempt)
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=45) as response:
                if response.status == 206:
                    if not response.headers.get('Content-Range', '').startswith(f'bytes {offset}-'):
                        raise ValueError('Invalid Content-Range: ' + name)
                    mode = 'ab'
                elif response.status == 200:
                    offset, mode = 0, 'wb'
                else:
                    raise ValueError('Unexpected HTTP status')
                previous = time.monotonic()
                with partial.open(mode) as stream:
                    while True:
                        chunk = response.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        if offset + len(chunk) > item['size']:
                            raise ValueError('Response larger than metadata: ' + name)
                        stream.write(chunk)
                        offset += len(chunk)
                        if time.monotonic() - previous >= 5:
                            update(name, downloaded_bytes=offset)
                            previous = time.monotonic()
            if offset != item['size']:
                raise ValueError('Incomplete download: ' + name)
            break
        except Exception as error:
            update(name, status='retrying' if attempt < 5 else 'failed', error_type=type(error).__name__, downloaded_bytes=partial.stat().st_size if partial.exists() else 0)
            if attempt == 5:
                raise
            time.sleep(min(2 ** attempt, 15))
    update(name, status='verifying', downloaded_bytes=item['size'])
    result = verify(partial, item)
    if target.exists():
        raise FileExistsError(name)
    partial.rename(target)
    update(name, status='verified', **result)
    print(json.dumps({'file': name, 'status': 'verified', 'bytes': result['bytes']}), flush=True)
    return name, result

def main():
    DEST.mkdir(exist_ok=True)
    request = urllib.request.Request(f'https://huggingface.co/api/models/{REPO}/revision/{REV}?blobs=true', headers={'User-Agent': 'MindMate-T079-Pinned-Model-Comparison'})
    with urllib.request.urlopen(request, timeout=30) as response:
        metadata = json.load(response)
    if metadata['sha'] != REV:
        raise ValueError('Revision mismatch')
    selected = [item for item in metadata['siblings'] if item['rfilename'] in ALLOWED]
    if {item['rfilename'] for item in selected} != ALLOWED:
        raise ValueError('Required file set changed')
    for item in selected:
        if Path(item['rfilename']).name != item['rfilename']:
            raise ValueError('Invalid path')
    update(status='downloading', expected_total_bytes=sum(item['size'] for item in selected), file_count=len(selected))
    # Two independent shard streams share bandwidth while metadata files finish quickly.
    selected.sort(key=lambda item: item['size'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        files = dict(pool.map(download, selected))
    manifest = {'repository': REPO, 'revision': REV, 'downloaded_unix_s': time.time(), 'files': files, 'total_bytes': sum(value['bytes'] for value in files.values()), 'credentials_used': False}
    save_json(ROOT / 'model-manifest.json', manifest)
    update(status='complete', total_verified_bytes=manifest['total_bytes'])
    print(json.dumps({'status': 'complete', 'files': len(files), 'bytes': manifest['total_bytes']}), flush=True)

if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        update(status='failed', error_type=type(error).__name__)
        print(json.dumps({'status': 'failed', 'error_type': type(error).__name__}), flush=True)
        raise SystemExit(1)
