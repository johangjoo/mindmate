"""Account-scoped voice API; credentials and audio stay outside the browser API."""
import math
import re
from urllib.parse import quote, urlsplit

import httpx

MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
MODELS = ('qwen-0.6b', 'qwen-1.7b')
AUDIO_TYPES = ('audio/wav', 'audio/x-wav', 'audio/wave', 'audio/webm', 'video/webm',
               'audio/mpeg', 'audio/mp3', 'audio/mp4', 'audio/x-m4a')


class VoiceLibraryError(ValueError):
    def __init__(self, code='voice_service_error', status=502):
        self.code, self.status = code, status
        super().__init__(code)


def voice_id(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{32}', value):
        raise VoiceLibraryError('invalid_voice_id', 400)
    return value


def selection(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {'voice_id', 'revision', 'tts_model'}
            or type(value['revision']) is not int or value['revision'] < 1
            or value['tts_model'] not in MODELS):
        raise VoiceLibraryError('invalid_voice_response')
    return dict(voice_id=voice_id(value['voice_id']), revision=value['revision'], tts_model=value['tts_model'])


def validate_voice(value):
    if not isinstance(value, dict):
        raise VoiceLibraryError('invalid_voice_response')
    try:
        result = {key: value[key] for key in ('voice_id', 'name', 'status', 'transcript', 'revision',
                                               'duration_s', 'created_at', 'updated_at', 'error')}
        if 'detected_language' in value:
            language = value['detected_language']
            if language is not None and (not isinstance(language, str) or not re.fullmatch('[a-z]{2,3}', language)):
                raise ValueError()
            result['detected_language'] = language
        voice_id(result['voice_id'])
        if (not isinstance(result['name'], str) or not 1 <= len(result['name']) <= 120
                or result['status'] not in ('processing', 'review', 'ready', 'error')
                or not isinstance(result['transcript'], str) or len(result['transcript']) > 2000
                or type(result['revision']) is not int or result['revision'] < 0
                or any(not isinstance(result[key], str) or len(result[key]) > 80 for key in ('created_at', 'updated_at'))):
            raise ValueError()
        duration = result['duration_s']
        if duration is not None and (type(duration) not in (int, float) or not math.isfinite(duration) or not 0 <= duration <= 60):
            raise ValueError()
        if result['status'] == 'ready' and (result['revision'] < 1 or not result['transcript'].strip()):
            raise ValueError()
        # Only error identifiers may cross into the UI, never upstream exception text.
        if result['error'] is not None and (not isinstance(result['error'], str)
                or not re.fullmatch('[a-z0-9_]{1,80}', result['error'])):
            result['error'] = 'voice_processing_error'
        return result
    except (KeyError, TypeError, ValueError):
        raise VoiceLibraryError('invalid_voice_response') from None


class VoiceLibraryClient:
    def __init__(self, config, *, transport=None):
        base = config.memory_server_url.rstrip('/')
        parts = urlsplit(base)
        user = config.memory_user_id
        if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or not isinstance(user, str)
                or not user or user in ('.', '..') or not config.memory_api_key):
            raise VoiceLibraryError('voice_config_error', 503)
        self.endpoint = base + '/users/' + quote(user, safe='') + '/voices'
        self.key = config.memory_api_key
        self.transport = transport

    async def _request(self, method, suffix='', *, body=None, audio=None, media_type=None, name=None):
        headers = {'X-API-Key': self.key, 'Accept': 'application/json'}
        if audio is not None:
            headers['Content-Type'] = media_type
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30 if audio is not None else 10, connect=5), follow_redirects=False,
                    transport=self.transport) as client:
                async with client.stream(method, self.endpoint + suffix, headers=headers,
                        params={'name': name} if name is not None else None,
                        json=body, content=audio) as response:
                    if not 200 <= response.status_code < 300:
                        codes = {400: 'invalid_voice_request', 401: 'voice_auth_error', 403: 'voice_auth_error',
                            404: 'voice_not_found', 409: 'voice_conflict', 413: 'voice_too_large',
                            415: 'voice_format_error', 422: 'invalid_voice_request', 429: 'voice_busy', 503: 'voice_service_unavailable'}
                        status = response.status_code if response.status_code in codes else 502
                        raise VoiceLibraryError(codes.get(response.status_code, 'voice_service_error'), status)
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_RESPONSE_BYTES:
                            raise VoiceLibraryError('invalid_voice_response')
                    import json
                    return json.loads(data)
        except VoiceLibraryError:
            raise
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise VoiceLibraryError('voice_service_unavailable', 503) from None

    async def list(self):
        data = await self._request('GET')
        if (not isinstance(data, dict) or not isinstance(data.get('voices'), list)
                or len(data['voices']) > 100 or not isinstance(data.get('limits'), dict)
                or 'selection' not in data
                or not isinstance(data.get('supported_models'), list)
                or any(model not in MODELS for model in data['supported_models'])):
            raise VoiceLibraryError('invalid_voice_response')
        voices = [validate_voice(v) for v in data['voices']]
        selected = selection(data.get('selection'))
        # The server validates immutable old revisions. Editing a transcript must
        # not silently move the selected reference to the latest revision.
        if selected and not any(v['voice_id'] == selected['voice_id'] and v['revision'] >= selected['revision']
                and v['status'] == 'ready' for v in voices):
            raise VoiceLibraryError('invalid_voice_response')
        limits = {key: value for key, value in data['limits'].items()
                  if re.fullmatch('[a-z_]{1,40}', key) and type(value) in (int, float)
                  and math.isfinite(value) and 0 <= value <= 100_000_000}
        return dict(voices=voices, selection=selected, limits=limits,
                    supported_models=list(dict.fromkeys(data['supported_models'])))

    async def get(self, identifier):
        return validate_voice(await self._request('GET', '/' + voice_id(identifier)))

    async def upload(self, name, audio, media_type):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise VoiceLibraryError('invalid_voice_name', 400)
        if not isinstance(audio, bytes) or not 1 <= len(audio) <= MAX_AUDIO_BYTES:
            raise VoiceLibraryError('voice_too_large', 413)
        media_type = (media_type or '').split(';', 1)[0].strip().lower()
        if media_type not in AUDIO_TYPES:
            raise VoiceLibraryError('voice_format_error', 415)
        return validate_voice(await self._request('POST', audio=audio, media_type=media_type, name=name.strip()))

    async def transcript(self, identifier, text):
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
            raise VoiceLibraryError('invalid_voice_transcript', 400)
        return validate_voice(await self._request('PATCH', '/' + voice_id(identifier), body={'transcript': text.strip()}))

    async def select(self, value):
        chosen = selection(value)
        data = await self._request('PUT', '/selection', body=chosen or {'voice_id': None})
        if not isinstance(data, dict) or 'selection' not in data:
            raise VoiceLibraryError('invalid_voice_response')
        result = selection(data['selection'])
        if result != chosen:
            raise VoiceLibraryError('voice_selection_mismatch')
        return {'selection': result}

    async def delete(self, identifier):
        data = await self._request('DELETE', '/' + voice_id(identifier))
        if not isinstance(data, dict) or data.get('deleted') is not True or 'selection' not in data:
            raise VoiceLibraryError('invalid_voice_response')
        return {'deleted': True, 'selection': selection(data['selection'])}
