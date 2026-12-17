from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from http.client import IncompleteRead
from inspect import getattr_static
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import quote, urlencode


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


urlopen = build_opener(NoRedirect()).open

REFERENCE_TTS_MODELS = ("qwen-0.6b", "qwen-1.7b", "voxcpm2")
TTS_MODELS = ("cosyvoice", *REFERENCE_TTS_MODELS)
TTS_LANGUAGES = ("ko", "ja", "en", "zh", "auto")


class TTSModelMismatchError(RuntimeError):
    pass


@dataclass(slots=True, frozen=True)
class CosyVoiceTTSClient:
    base_url: str
    expected_sample_rate: int = 24000
    timeout_seconds: float = 120.0
    api_key: str = ''
    tts_model: str = 'cosyvoice'
    custom_voice_id: str | None = None
    custom_voice_revision: int | None = None
    response_language: str = "ko"

    def __post_init__(self):
        if self.tts_model not in TTS_MODELS:
            raise ValueError('Unsupported TTS model')
        if self.response_language not in TTS_LANGUAGES:
            raise ValueError('Unsupported response language')
        if self.custom_voice_id is not None or self.custom_voice_revision is not None:
            if (not isinstance(self.custom_voice_id, str) or not re.fullmatch('[0-9a-f]{32}', self.custom_voice_id)
                    or type(self.custom_voice_revision) is not int or self.custom_voice_revision < 1
                    or self.tts_model not in REFERENCE_TTS_MODELS or not self.api_key):
                raise ValueError('Invalid custom voice selection')

    @classmethod
    def from_config(cls, config, **kwargs):
        public = config.memory_server_url.rstrip('/') + '/users/' + quote(config.memory_user_id, safe='') + '/inference/tts'
        key = config.memory_api_key if config.tts_server_url == public else ''
        if key and not public.startswith('https://'):
            raise ValueError('Public inference requires HTTPS')
        return cls(config.tts_server_url, expected_sample_rate=config.profile.sample_rate,
                   timeout_seconds=kwargs.get('timeout_seconds', config.tts_timeout_seconds), api_key=key,
                   tts_model=kwargs.get('tts_model', getattr(config, 'tts_model', 'cosyvoice')),
                   response_language=kwargs.get('response_language', 'ko'))

    def with_response_language(self, code: str) -> CosyVoiceTTSClient:
        """Pin this utterance's language without changing the reference or other callers."""
        if code not in TTS_LANGUAGES:
            raise ValueError('Unsupported response language')
        if self.tts_model == 'cosyvoice' or code == self.response_language:
            return self
        return replace(self, response_language=code)

    def auth_headers(self):
        return {'X-API-Key': self.api_key} if self.api_key else {}

    async def with_account_voice(self) -> CosyVoiceTTSClient | str:
        """Return the pinned external client or a saved native Realtime voice."""
        if not self.api_key:
            return self
        suffix = '/inference/tts'
        if not self.base_url.startswith('https://') or not self.base_url.endswith(suffix):
            raise ValueError('Voice selection requires the authenticated account endpoint')
        url = self.base_url[:-len(suffix)] + '/voices'
        library = await asyncio.to_thread(self._read_json, url, 131072)
        if not isinstance(library, dict) or 'selection' not in library:
            raise ValueError('Invalid account voice library')
        if 'preference' in library:
            selection = library['preference']
            if selection is not None:
                if not isinstance(selection, dict):
                    raise ValueError('Invalid account voice preference')
                mode = selection.get('mode')
                if mode == 'realtime':
                    voice = selection.get('voice')
                    catalog = library.get('realtime_voices')
                    if (not isinstance(voice, str) or not re.fullmatch('[a-z0-9_-]{1,40}', voice)
                            or not isinstance(catalog, list) or voice not in catalog):
                        raise ValueError('Invalid account Realtime voice')
                    return voice
                if mode != 'custom':
                    raise ValueError('Unknown account output mode')
        else:
            selection = library['selection']
        if selection is None:
            return replace(self, custom_voice_id=None, custom_voice_revision=None)
        if (not isinstance(selection, dict) or selection.get('tts_model') not in REFERENCE_TTS_MODELS
                or not selection.get('voice_id') or 'revision' not in selection):
            raise ValueError('Invalid account voice selection')
        # An older selection may name Qwen. Pin the same clip and revision to
        # this client's current engine, leaving the account preference intact.
        return replace(self, custom_voice_id=selection['voice_id'], custom_voice_revision=selection['revision'])

    def _voice_parameters(self):
        if self.custom_voice_id is None:
            return {}
        return {'custom_voice_id': self.custom_voice_id, 'custom_voice_revision': self.custom_voice_revision}

    async def verify(self) -> dict[str, object]:
        return await asyncio.to_thread(self._get_health)

    async def stream_pcm(self, text: str, character_id: str = "study") -> AsyncIterator[bytes]:
        options = self._voice_parameters()
        # Omission preserves the old Korean request shape, including on unpatched clients.
        if self.tts_model != 'cosyvoice' and self.response_language != 'ko':
            options['response_language'] = self.response_language
        payload = json.dumps(
            {"text": text, "character_id": character_id, "tts_model": self.tts_model, **options},
            ensure_ascii=False,
        ).encode("utf-8")
        request = Request(
            url=f"{self.base_url}/v1/tts",
            data=payload,
            headers={
                **self.auth_headers(),
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/octet-stream",
                "User-Agent": "MindmateTTSClient/1.0",
            },
            method="POST",
        )

        try:
            response = await asyncio.to_thread(urlopen, request, timeout=self.timeout_seconds)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"TTS server request failed (HTTP {exc.code})") from None
        except URLError as exc:
            raise RuntimeError(f"TTS server connection failed: {exc}") from exc

        try:
            actual_model = response.headers.get('X-TTS-Model')
            # Older CosyVoice endpoints omit this header. For VoxCPM2 also
            # check the active engine, as legacy requests can use model aliases.
            if actual_model != self.tts_model and not (actual_model is None and self.tts_model == 'cosyvoice'):
                raise TTSModelMismatchError('TTS response model does not match the selected model')
            if self.tts_model == 'qwen-1.7b':
                # Older gateways omit the engine header. An explicit engine must match.
                engine = response.headers.get('X-TTS-Engine')
                if engine is not None and engine != self.tts_model:
                    raise TTSModelMismatchError('TTS engine does not match the selected model')
            if self.tts_model == 'voxcpm2' and response.headers.get('X-TTS-Engine') != self.tts_model:
                raise TTSModelMismatchError('Unexpected speech synthesis engine')
            default_language = None if self.tts_model == 'voxcpm2' else 'ko'
            if (self.tts_model != 'cosyvoice'
                    and response.headers.get('X-Response-Language', default_language) != self.response_language):
                raise TTSModelMismatchError('TTS response language does not match the selected language')
            actual_voice = response.headers.get('X-Voice-ID')
            actual_revision = response.headers.get('X-Voice-Revision')
            if self.custom_voice_id is not None:
                if actual_voice != self.custom_voice_id or actual_revision != str(self.custom_voice_revision):
                    raise TTSModelMismatchError('TTS response voice does not match the selected voice')
            elif actual_voice is not None or actual_revision is not None:
                raise TTSModelMismatchError('Unexpected custom voice response')
            sample_rate = int(response.headers.get("X-Sample-Rate", "0"))
            if sample_rate != self.expected_sample_rate:
                raise RuntimeError(
                    f"TTS sample rate mismatch: expected {self.expected_sample_rate}, got {sample_rate}"
                )

            # read() can wait for the next HTTP chunk and lose the bytes it
            # already gathered if the connection breaks before the terminator.
            # Keep read-only adapters and CosyVoice on their legacy path.
            incremental = (self.tts_model != 'cosyvoice'
                           and callable(getattr_static(response, 'read1', None)))
            read = response.read1 if incremental else response.read
            length = response.headers.get('Content-Length') if incremental else None
            expected = int(length) if length is not None and not getattr(response, 'chunked', False) else None
            carry = b''
            received = 0
            while True:
                chunk = await asyncio.to_thread(read, 8192)
                if not chunk:
                    break
                if incremental:
                    received += len(chunk)
                    chunk = carry + chunk
                    end = len(chunk) & ~1
                    chunk, carry = chunk[:end], chunk[end:]
                if chunk:
                    yield chunk
            if expected is not None and received < expected:
                raise IncompleteRead(b'', expected - received)
            if carry:
                raise ValueError("Incomplete PCM16 sample")
        finally:
            response.close()

    def _read_json(self, url: str, limit: int):
        request = Request(
            url=url,
            headers={"Accept": "application/json", "User-Agent": "MindmateTTSClient/1.0", **self.auth_headers()},
            method="GET",
        )
        try:
            with urlopen(request, timeout=min(self.timeout_seconds, 10.0)) as response:
                raw = response.read(limit + 1)
                if len(raw) > limit:
                    raise RuntimeError('TTS response exceeds the size limit')
                return json.loads(raw.decode('utf-8'))
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f'TTS server request failed (HTTP {exc.code})') from None
        except URLError as exc:
            raise RuntimeError('TTS server connection failed') from exc

    def _get_health(self) -> dict[str, object]:
        params = {'tts_model': self.tts_model, **self._voice_parameters()}
        query = '?' + urlencode(params) if self.api_key or self.tts_model != 'cosyvoice' else ''
        result = self._read_json(f'{self.base_url}/health{query}', 65536)
        if not isinstance(result, dict) or result.get("status") != "ready":
            raise RuntimeError('Unexpected TTS health response')
        if (self.tts_model == 'qwen-1.7b' and 'loaded_model' in result
                and result['loaded_model'] != self.tts_model):
            raise TTSModelMismatchError('Loaded TTS model does not match the selected model')
        if self.tts_model == 'voxcpm2' and result.get('loaded_model') != self.tts_model:
            raise TTSModelMismatchError('VoxCPM2 is not loaded')
        return result
