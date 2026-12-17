"""Notebook benchmark contract, separate from the production intent client."""
import asyncio
import json
import math
import re
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx

from proactive.intent_protocol import unique_pairs


JHJ_VARIANTS = ('v1', 'v2', 'j', 'v2_legacy')
YSI_VARIANTS = ('v3', 'v3_5')
VARIANTS = JHJ_VARIANTS + YSI_VARIANTS
ERRORS = ('invalid_model_output', 'output_limit', 'inference_error')
OPTIONAL_TIMES = ('generation_s', 'preprocess_s', 'postprocess_s')
REQUIRED_TIMES = ('setup_s', 'decode_s', 'server_s')


def request(url, headers, method, body, timeout, *, trust_env=None):
    # Use httpx for the public HTTPS gateway; never follow credential redirects.
    options = {} if trust_env is None else {'trust_env': trust_env}
    with httpx.Client(timeout=timeout, follow_redirects=False, **options) as client:
        with client.stream(method, url, headers=headers, json=body) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 2*1024*1024:
                    raise ValueError('Benchmark response too large')
    return json.loads(data, object_pairs_hook=unique_pairs)


def number(value, *, minimum=0):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= minimum
    except OverflowError:
        return False


def integer(value, *, minimum=0):
    return type(value) is int and value >= minimum


def finite_json(value):
    if value is None or type(value) in (str, bool):
        return True
    if type(value) in (float, int):
        return number(value, minimum=-math.inf)
    if isinstance(value, list):
        return all(finite_json(v) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and finite_json(v) for k, v in value.items())
    return False


def validate_v3_response(data):
    # Use the exact PC parser instead of maintaining a second enum/length contract.
    from proactive.ysi_score import (SCORE_PROMPT_SHA256, SCORE_YSI_REF, SCORE_35_PROMPT_SHA256,
                                    SCORE_35_YSI_REF, parse_v3, valid_score)

    prompt_id, digest, ref = {
        'v3': ('ysi-v3-score-original', SCORE_PROMPT_SHA256, SCORE_YSI_REF),
        'v3_5': ('ysi-v3.5-leisure', SCORE_35_PROMPT_SHA256, SCORE_35_YSI_REF),
    }[data['variant']]
    expected_config = dict(prompt_id=prompt_id, language='en', min_pixels=4096,
                           max_pixels=262144, max_new_tokens=160,
                           verdict_basis='score_candidate_requires_threshold',
                           prompt_hash_scope='system_prompt_utf8')
    if (data['prompt_sha256'] != digest or data['ysi_ref'] != ref
            or not integer(data['config'].get('min_pixels'), minimum=1)
            or any(data['config'].get(key) != value for key, value in expected_config.items())):
        raise ValueError('Invalid V3 source metadata')
    if data['valid']:
        prediction, candidate, issues = parse_v3(data['raw'])
        if (not valid_score(data['prediction'].get('score')) or not valid_score(data['score'])
                or data['prediction'] != prediction or data['score'] != prediction['score']
                or data['raw_decision'] != prediction['decision'] or data['now'] != prediction['now']
                or data['allowed'] is not candidate or data['issues'] != issues):
            raise ValueError('Inconsistent V3 prediction')
    elif (data['prediction'] is not None or data['score'] is not None or data['raw_decision'] is not None
          or data['now'] != '' or data['issues'] != []
          or (data['raw'] is not None and not isinstance(data['raw'], str))):
        raise ValueError('Inconsistent V3 model error')


def validate_response(data, request_id, variant, frames):
    if not isinstance(data, dict) or not finite_json(data):
        raise ValueError('Invalid benchmark response')
    required = {'schema', 'request_id', 'variant', 'observed_at', 'frame_count',
                'valid', 'allowed', 'now', 'prediction', 'error', 'input_tokens',
                'output_tokens', 'run_index', 'server_instance', 'model_loaded_for_request',
                'config', 'ysi_ref', 'reminder_enabled', 'prompt_sha256',
                *OPTIONAL_TIMES, *REQUIRED_TIMES}
    if variant in YSI_VARIANTS:
        required.update(('raw', 'score', 'raw_decision', 'issues', 'request_prompt_sha256'))
    if not required.issubset(data):
        raise ValueError('Incomplete benchmark response')
    if (type(data['schema']) is not int or data['schema'] != 1
            or data['request_id'] != request_id or data['variant'] != variant
            or not number(data['observed_at']) or data['observed_at'] != frames[-1]['timestamp']
            or not integer(data['frame_count']) or data['frame_count'] != len(frames)):
        raise ValueError('Benchmark response mismatch')
    if type(data['valid']) is not bool or not isinstance(data['now'], str):
        raise ValueError('Invalid benchmark verdict')
    if data['valid']:
        if (type(data['allowed']) is not bool or data['error'] is not None
                or not data['now'].strip() or not isinstance(data['prediction'], dict)):
            raise ValueError('Inconsistent benchmark verdict')
    elif (data['allowed'] is not None or data['error'] not in ERRORS
          or (data['prediction'] is not None and not isinstance(data['prediction'], dict))):
        raise ValueError('Inconsistent benchmark error')
    for field in REQUIRED_TIMES:
        if not number(data[field]):
            raise ValueError('Invalid benchmark timing')
    for field in OPTIONAL_TIMES:
        if data[field] is not None and not number(data[field]):
            raise ValueError('Invalid benchmark timing')
    for field in ('input_tokens', 'output_tokens'):
        if data[field] is not None and not integer(data[field]):
            raise ValueError('Invalid benchmark token count')
    if (not integer(data['run_index'], minimum=1)
            or not isinstance(data['server_instance'], str) or not data['server_instance'].strip()
            or type(data['model_loaded_for_request']) is not bool
            or data['reminder_enabled'] is not False
            or not isinstance(data['ysi_ref'], str) or not data['ysi_ref'].strip()):
        raise ValueError('Invalid benchmark metadata')
    digest = data['prompt_sha256']
    if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)):
        raise ValueError('Invalid benchmark prompt hash')
    optional = {'request_prompt_sha256', 'issues', 'execution_backend', 'relay_s'}.intersection(data)
    if 'execution_backend' in optional and data['execution_backend'] != 'notebook':
        raise ValueError('Invalid benchmark execution backend')
    if 'relay_s' in optional and not number(data['relay_s']):
        raise ValueError('Invalid benchmark relay timing')
    if 'request_prompt_sha256' in optional:
        digest = data['request_prompt_sha256']
        if ((digest is None and data['valid'])
                or (digest is not None and (not isinstance(digest, str)
                                            or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)))):
            raise ValueError('Invalid benchmark request prompt hash')
    if 'issues' in optional:
        issues = data['issues']
        if (not isinstance(issues, list) or len(issues) > 64
                or any(not isinstance(issue, str) or not issue.strip() or len(issue) > 2000
                       for issue in issues)):
            raise ValueError('Invalid benchmark issues')
    config = data['config']
    if not isinstance(config, dict) or any(
        not isinstance(config.get(k), str) or not config[k].strip()
        for k in ('prompt_id', 'language', 'verdict_basis')
    ) or any(not integer(config.get(k), minimum=1) for k in ('max_pixels', 'max_new_tokens')):
        raise ValueError('Invalid benchmark configuration')
    if variant in YSI_VARIANTS:
        validate_v3_response(data)
    return {key: data[key] for key in required | optional}


class BenchmarkClient:
    def __init__(self, url, user_id, api_key):
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Public benchmark requires HTTPS')
        self.url = url.rstrip('/') + '/users/' + quote(user_id, safe='') + '/inference/vlm/v1/benchmark'
        self.headers = {'X-API-Key': api_key}

    def _request(self, body):
        return request(self.url, self.headers, 'POST', body, 90)

    async def infer(self, frames, variant):
        if variant not in VARIANTS or len(frames) != (1 if variant == 'v1' else 3):
            raise ValueError('Invalid benchmark frame count')
        if any(not number(f.get('timestamp')) or not isinstance(f.get('jpeg'), str) or not f['jpeg'] for f in frames):
            raise ValueError('Invalid benchmark frame')
        if any(abs(f['timestamp']-frames[0]['timestamp']-i*5) > .250001 for i, f in enumerate(frames)):
            raise ValueError('Invalid benchmark capture spacing')
        rid = str(uuid4())
        body = dict(request_id=rid, variant=variant,
                    frames=[dict(timestamp=f['timestamp'], jpeg=f['jpeg']) for f in frames])
        transport = asyncio.create_task(asyncio.to_thread(self._request, body))
        try:
            result = await asyncio.shield(transport)
        except asyncio.CancelledError:
            # Retain ownership until HTTP really finishes, even if our caller cancels.
            await asyncio.gather(transport, return_exceptions=True)
            raise
        return validate_response(result, rid, variant, frames)


class LocalBenchmarkClient(BenchmarkClient):
    """Explicit notebook-only transport; never accepts an arbitrary HTTP URL."""
    def __init__(self, token):
        if (not isinstance(token, str) or len(token) < 24 or len(token) > 512
                or any(not 33 <= ord(char) <= 126 for char in token)):
            raise ValueError('Invalid local benchmark token')
        self.url = 'http://127.0.0.1:18770/v1/benchmark'
        self.headers = {'Authorization': 'Bearer ' + token}

    def _request(self, body):
        # Ignore proxy environment variables for loopback images and credentials.
        return request(self.url, self.headers, 'POST', body, 90, trust_env=False)
