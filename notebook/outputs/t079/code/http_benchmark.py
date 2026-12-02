"""T079 HTTP replay. Only fixed synthetic fixtures; no camera or voice calls.

HTTP requires current timestamps, unlike direct replay's fixed 0/5/10 timestamps.
Compare per-request roundtrip minus server duration; token counts can differ.
The PC target must be invoked only after the PC owner confirms readiness.
"""
import argparse
import base64
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time
from uuid import uuid4

import httpx

from local_server import HOST, PORT, read_token

FIXTURE_SHA = '4fb11968d239a712353f87d117791b0bf1280841572a59304543ebc5958d7a00'
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from pc_test_app.benchmark_client import BenchmarkClient, validate_response

SAFE_FIELDS = ('schema', 'variant', 'frame_count', 'valid', 'allowed', 'error',
               'generation_s', 'preprocess_s', 'postprocess_s', 'setup_s', 'decode_s',
               'server_s', 'input_tokens', 'output_tokens', 'run_index', 'server_instance',
               'model_loaded_for_request', 'prompt_sha256', 'request_prompt_sha256',
               'ysi_ref', 'reminder_enabled')
CONFIG_FIELDS = ('prompt_id', 'language', 'max_pixels', 'max_new_tokens', 'verdict_basis',
                 'prompt_hash_scope')


def fixture_bytes(folder):
    data = [(Path(folder)/f'{i}.jpg').read_bytes() for i in range(3)]
    if any(hashlib.sha256(item).hexdigest() != FIXTURE_SHA for item in data):
        raise ValueError('fixture_hash_mismatch')
    return data


def request_body(images, variant, timestamp=None):
    timestamp = time.time() if timestamp is None else timestamp
    if not math.isfinite(timestamp) or timestamp < 10:
        raise ValueError('invalid_capture_time')
    frames = [dict(timestamp=timestamp-10+5*i, jpeg=base64.b64encode(data).decode('ascii'))
              for i, data in enumerate(images)]
    if variant == 'v1':
        frames = frames[-1:]
    return dict(request_id=str(uuid4()), variant=variant, frames=frames)


def sanitize_response(data, roundtrip):
    row = {key: data[key] for key in SAFE_FIELDS if key in data}
    row['config'] = {key: data['config'][key] for key in CONFIG_FIELDS if key in data['config']}
    row['issue_count'] = len(data.get('issues', []))
    row['roundtrip_s'] = roundtrip
    row['outside_server_s'] = roundtrip-data['server_s']
    return row


def write_report(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name+'.tmp')
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    temp.replace(path)


def summarize(rows):
    fields = ('generation_s', 'server_s', 'roundtrip_s', 'outside_server_s')
    result = dict(runs=len(rows))
    for key in fields:
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        if values:
            result[key] = dict(median=statistics.median(values), minimum=min(values), maximum=max(values))
    return result


def target_connection(target, token_file):
    if target == 'local':
        return f'http://{HOST}:{PORT}/v1/benchmark', {'Authorization': 'Bearer '+read_token(token_file)}
    if target != 'pc':
        raise ValueError('unknown_target')
    # Read existing configuration only. This does not start any product services.
    from src.config import load_config
    config = load_config()
    client = BenchmarkClient(config.memory_server_url, config.memory_user_id, config.memory_api_key)
    return client.url, client.headers


def run_http(url, headers, body):
    # Disable proxy environment even for loopback and never redirect credentials.
    with httpx.Client(timeout=90, follow_redirects=False, trust_env=False) as client:
        started = time.perf_counter()
        with client.stream('POST', url, headers=headers, json=body) as response:
            response.raise_for_status()
            received = bytearray()
            for chunk in response.iter_bytes():
                received.extend(chunk)
                if len(received) > 2*1024*1024:
                    raise ValueError('response_size')
        roundtrip = time.perf_counter()-started
    data = validate_response(json.loads(received), body['request_id'], body['variant'], body['frames'])
    row = sanitize_response(data, roundtrip)
    row['capture_timestamps'] = [frame['timestamp'] for frame in body['frames']]
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=('local', 'pc'), required=True)
    parser.add_argument('--token-file', type=Path)
    parser.add_argument('--fixture-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--variant', choices=('v1', 'v2', 'j', 'v2_legacy'), default='v2_legacy')
    parser.add_argument('--repeat', type=int, default=3, help='Measured repeats after first HTTP call')
    args = parser.parse_args(argv)
    if not 0 <= args.repeat <= 20:
        parser.error('--repeat must be between 0 and 20')
    if args.target == 'local' and args.token_file is None:
        parser.error('--token-file required for local')
    if args.output.exists():
        parser.error('output already exists; use a new path')
    report = dict(schema=1, target=args.target, status='starting', runs=[],
                  fixture_sha256=[FIXTURE_SHA]*3, variant=args.variant,
                  repeat_after_first=args.repeat,
                  timing_note='No capture wait. HTTP uses current wall-clock timestamps with offsets -10/-5/0; direct uses 0/5/10. Token counts may differ. outside_server_s includes transport, gateway, scheduling and HTTP overhead; it is not pure upload time.',
                  privacy='Only numeric and allowlisted configuration/hash metadata; no observations or credentials.')
    manifest_path = Path(__file__).resolve().parents[1]/'kit'/'snapshot-manifest.json'
    if manifest_path.is_file():
        report['expected_snapshot_manifest'] = json.loads(manifest_path.read_text('utf-8'))
        report['source_identity_note'] = 'Expected transferred snapshot only; HTTP response does not attest loaded source file hashes.'
    write_report(args.output, report)
    try:
        images = fixture_bytes(args.fixture_dir)
        url, headers = target_connection(args.target, args.token_file)
        for index in range(args.repeat+1):
            row = run_http(url, headers, request_body(images, args.variant))
            row.update(sample_index=index, first_http_in_this_batch=index == 0)
            report['runs'].append(row)
            report['summary'] = dict(all_including_first=summarize(report['runs']), subsequent_only=summarize(report['runs'][1:]))
            report['status'] = 'running'
            if row['error'] == 'inference_error' or row['generation_s'] is None:
                report['status'] = 'failed'
            write_report(args.output, report)
            print(json.dumps({key: row.get(key) for key in ('sample_index', 'generation_s', 'server_s', 'roundtrip_s', 'outside_server_s', 'input_tokens', 'output_tokens', 'valid', 'error')}), flush=True)
            if report['status'] == 'failed':
                return 1
        report['status'] = 'complete'
        write_report(args.output, report)
        return 0
    except Exception as exc:
        report.update(status='failed', failure_type=type(exc).__name__)
        if isinstance(exc, httpx.HTTPStatusError):
            report['http_status'] = exc.response.status_code
        write_report(args.output, report)
        print(json.dumps(dict(event='failed', exception_type=type(exc).__name__, http_status=report.get('http_status'))), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
