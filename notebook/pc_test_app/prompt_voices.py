"""Account-owned Live prompt voices; only explicit UI actions create or delete."""
from datetime import datetime, timedelta
import json
import math
import re
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx

from pc_test_app.voice_library import VoiceLibraryError
from src.live_client import validate_prompt_voice_id

STATUSES = frozenset(('creating', 'ready', 'failed', 'outcome_unknown', 'deleting',
                      'delete_failed', 'delete_unknown', 'deleted'))
MAX_RESPONSE_BYTES = 1024 * 1024
LIMITS = dict(name_chars=256, prompt_chars=2000, organization_voices=100,
              max_voices=5, max_pending_per_user=1)
_NOT_DISPATCHED = {
    401: frozenset(('API key required. Pass X-API-Key header.', 'Invalid API key.')),
    403: frozenset(('Live is not enabled for this account.', 'live_voice_creation_not_enabled')),
    413: frozenset(('live_voice_request_too_large',)),
    422: frozenset(('invalid_voice_request', 'invalid_request_id', 'invalid_voice_name',
                    'invalid_voice_prompt', 'invalid_user')),
    409: frozenset(('live_voice_limit_reached', 'voice_creation_in_progress')),
}


def request_id(value):
    try:
        if (type(value) is not str or re.fullmatch(
                r'(?:[A-Fa-f0-9]{32}|[A-Fa-f0-9]{8}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{12})',
                value) is None):
            raise ValueError()
        return str(UUID(value))
    except (ValueError, TypeError):
        raise VoiceLibraryError('invalid_prompt_voice_request', 400) from None


def voice_id(value):
    try:
        return validate_prompt_voice_id(value)
    except ValueError:
        raise VoiceLibraryError('invalid_prompt_voice_id', 400) from None


def creation(value):
    if type(value) is not dict or set(value) != {'request_id', 'name', 'prompt'}:
        raise VoiceLibraryError('invalid_prompt_voice_request', 400)
    if (type(value['name']) is not str or not 1 <= len(value['name']) <= 256
            or not value['name'].strip() or type(value['prompt']) is not str
            or not 1 <= len(value['prompt']) <= 2000 or not value['prompt'].strip()):
        raise VoiceLibraryError('invalid_prompt_voice_request', 400)
    try:
        value['name'].encode('utf-8')
        value['prompt'].encode('utf-8')
    except UnicodeError:
        raise VoiceLibraryError('invalid_prompt_voice_request', 422) from None
    return {**value, 'request_id': request_id(value['request_id'])}


def record(value):
    try:
        fields = ('request_id', 'voice_id', 'name', 'prompt', 'status', 'created_at', 'updated_at', 'error')
        if type(value) is not dict or not set(fields) <= set(value):
            raise ValueError()
        result = {key: value[key] for key in fields}
        result.update(creation({key: result[key] for key in ('request_id', 'name', 'prompt')}))
        if type(result['status']) is not str or result['status'] not in STATUSES:
            raise ValueError()
        if result['voice_id'] is not None:
            voice_id(result['voice_id'])
        elif result['status'] in ('ready', 'deleting', 'delete_failed', 'delete_unknown', 'deleted'):
            raise ValueError()
        for key in ('created_at', 'updated_at'):
            if type(result[key]) is not str or len(result[key]) > 80:
                raise ValueError()
            if datetime.fromisoformat(result[key]).utcoffset() != timedelta(0):
                raise ValueError()
        if result['error'] is not None and (type(result['error']) is not str
                or not re.fullmatch('[a-z0-9_]{1,80}', result['error'])):
            result['error'] = 'prompt_voice_processing_error'
        if result['status'] == 'creating' and (result['voice_id'] is not None or result['error'] is not None):
            raise ValueError()
        return result
    except (ValueError, TypeError, KeyError):
        raise VoiceLibraryError('invalid_prompt_voice_response', 502) from None


def listing(value):
    if (type(value) is not dict or not {'voices', 'requests', 'limits'} <= set(value)
            or type(value['voices']) is not list or type(value['requests']) is not list
            or len(value['voices']) > 100
            or type(value['limits']) is not dict):
        raise VoiceLibraryError('invalid_prompt_voice_response', 502)
    voices, requests = [record(r) for r in value['voices']], [record(r) for r in value['requests']]
    all_rows = voices + requests
    if (any(r['voice_id'] is None or r['status'] == 'deleted' for r in voices)
            or any(r['voice_id'] is not None for r in requests)
            or len({r['request_id'] for r in all_rows}) != len(all_rows)
            or len({r['voice_id'] for r in voices}) != len(voices)):
        raise VoiceLibraryError('invalid_prompt_voice_response', 502)
    if any(type(value['limits'].get(k)) is not int or value['limits'][k] != expected
           for k, expected in LIMITS.items()):
        raise VoiceLibraryError('invalid_prompt_voice_response', 502)
    limits = {k: value['limits'][k] for k in LIMITS}
    return dict(voices=voices, requests=requests, limits=limits)


def _unique_pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError()
        value[key] = item
    return value


def _invalid_constant(value):
    raise ValueError()


def _finite(value, depth=0):
    if depth > 40 or (type(value) is float and not math.isfinite(value)):
        raise ValueError()
    if type(value) is dict:
        for item in value.values():
            _finite(item, depth + 1)
    elif type(value) is list:
        for item in value:
            _finite(item, depth + 1)


def _decode(raw):
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
        _finite(value)
        if type(value) is not dict:
            raise ValueError()
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise VoiceLibraryError('invalid_prompt_voice_response', 502) from None


async def _response_json(response):
    raw = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
        raw.extend(chunk)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise VoiceLibraryError('invalid_prompt_voice_response', 502)
    return _decode(raw)


class PromptVoiceClient:
    def __init__(self, config, *, transport=None):
        try:
            base, user, key = config.memory_server_url, config.memory_user_id, config.memory_api_key
            if (type(base) is not str or not base
                    or any(ord(c) <= 32 or ord(c) == 127 for c in base)
                    or any(c in base for c in ('?', '#', '\\'))):
                raise ValueError()
            base = base.rstrip('/')
            parts = urlsplit(base)
            if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
                    or parts.password is not None or type(user) is not str or not 1 <= len(user) <= 256
                    or user in ('.', '..') or any(ord(c) < 32 or ord(c) == 127 for c in user)
                    or type(key) is not str or not key or any(ord(c) < 33 or ord(c) > 126 for c in key)):
                raise ValueError()
            _ = parts.port
            base.encode('utf-8')
            user.encode('utf-8')
            httpx.URL(base)
        except (AttributeError, TypeError, ValueError, UnicodeError, httpx.InvalidURL):
            raise VoiceLibraryError('prompt_voice_config_error', 503) from None
        self.endpoint = base + '/users/' + quote(user, safe='') + '/live/voices'
        self.key, self.transport = key, transport

    async def _request(self, method, suffix='', body=None):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5),
                    follow_redirects=False, trust_env=False, transport=self.transport) as client:
                async with client.stream(method, self.endpoint + suffix,
                        headers={'X-API-Key': self.key, 'Accept': 'application/json'}, json=body) as response:
                    if not 200 <= response.status_code < 300:
                        codes = {400: 'invalid_prompt_voice_request', 401: 'prompt_voice_auth_error',
                                 403: 'prompt_voice_auth_error', 404: 'prompt_voice_not_found',
                                 409: 'prompt_voice_conflict', 413: 'prompt_voice_too_large',
                                 422: 'invalid_prompt_voice_request', 429: 'prompt_voice_limit',
                                 503: 'prompt_voice_unavailable'}
                        status = response.status_code if response.status_code in codes else 502
                        error = VoiceLibraryError(codes.get(status, 'prompt_voice_service_error'), status)
                        if method == 'POST' and response.status_code in _NOT_DISPATCHED:
                            try:
                                detail = (await _response_json(response)).get('detail')
                                if type(detail) is str and detail in _NOT_DISPATCHED[response.status_code]:
                                    error.provider_not_dispatched = True
                            except (VoiceLibraryError, httpx.HTTPError, ValueError, UnicodeError):
                                # Unknown/malformed/truncated error bodies never prove non-dispatch.
                                pass
                        raise error
                    return await _response_json(response)
        except VoiceLibraryError:
            raise
        except httpx.DecodingError:
            raise VoiceLibraryError('invalid_prompt_voice_response', 502) from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, UnicodeError):
            raise VoiceLibraryError('prompt_voice_unavailable', 503) from None

    async def list(self):
        return listing(await self._request('GET'))

    async def create(self, value):
        value = creation(value)
        result = record(await self._request('POST', body=value))
        if any(result[k] != value[k] for k in ('request_id', 'name', 'prompt')):
            raise VoiceLibraryError('invalid_prompt_voice_response', 502)
        return result

    async def get_request(self, identifier):
        identifier = request_id(identifier)
        result = record(await self._request('GET', '/requests/' + quote(identifier, safe='')))
        if result['request_id'] != identifier:
            raise VoiceLibraryError('invalid_prompt_voice_response', 502)
        return result

    async def delete(self, identifier):
        identifier = voice_id(identifier)
        result = record(await self._request('DELETE', '/' + quote(identifier, safe='')))
        if result['voice_id'] != identifier:
            raise VoiceLibraryError('invalid_prompt_voice_response', 502)
        return result
