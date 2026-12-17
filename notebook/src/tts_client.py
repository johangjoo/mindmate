from __future__ import annotations

import asyncio
import json
import re
import threading
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import quote, urlencode


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


urlopen = build_opener(NoRedirect()).open

TTS_MODELS = ('cosyvoice', 'qwen-0.6b', 'qwen-1.7b')


def validate_tts_model(value: str) -> str:
    if type(value) is not str or value not in TTS_MODELS:
        raise ValueError('Unsupported TTS model')
    return value


class TTSModelMismatchError(RuntimeError):
    pass


_CLEANUP_WAIT_SECONDS = .05
_BACKGROUND_IO = set()


def _thread_io(function, *args, **kwargs):
    """Keep uncancellable thread work owned until it finishes, without logs."""
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    _BACKGROUND_IO.add(task)
    def completed(result):
        _BACKGROUND_IO.discard(result)
        if not result.cancelled():
            result.exception()
    task.add_done_callback(completed)
    return task


class _ResponseLease:
    """Close a late opener result or active reader exactly once, off the loop.

    urllib's buffered read may hold a lock needed by close(). Cancellation only
    abandons local delivery; remaining I/O can run until the HTTP socket timeout.
    It doesn't establish that the remote synthesis job has been cancelled.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self._response = None
        self._abandoned = False
        self._close_started = False

    def open(self, request, timeout):
        with self._lock:
            if self._abandoned:
                raise RuntimeError('TTS request cancelled before opening')
        try:
            response = urlopen(request, timeout=timeout)
        except HTTPError as error:
            self._publish(error)
            raise
        self._publish(response)
        return response

    def _publish(self, response):
        with self._lock:
            self._response = response
            abandoned = self._abandoned
        if abandoned:
            self.close()

    def abandon(self):
        with self._lock:
            self._abandoned = True
            return self._response is not None and not self._close_started

    def close(self):
        with self._lock:
            if self._response is None or self._close_started:
                return
            self._close_started = True
            response = self._response
        response.close()


@dataclass(slots=True, frozen=True)
class CosyVoiceTTSClient:
    base_url: str
    expected_sample_rate: int = 24000
    timeout_seconds: float = 120.0
    api_key: str = ''
    tts_model: str = 'cosyvoice'
    custom_voice_id: str | None = None
    custom_voice_revision: int | None = None
    response_language: str = 'ko'

    def __post_init__(self):
        validate_tts_model(self.tts_model)
        if type(self.response_language) is not str or self.response_language not in ('ko', 'ja', 'en', 'zh', 'auto'):
            raise ValueError('Unsupported TTS response language')
        if self.custom_voice_id is not None or self.custom_voice_revision is not None:
            if (not isinstance(self.custom_voice_id, str) or not re.fullmatch('[0-9a-f]{32}', self.custom_voice_id)
                    or type(self.custom_voice_revision) is not int or self.custom_voice_revision < 1
                    or self.tts_model not in ('qwen-0.6b', 'qwen-1.7b')):
                raise ValueError('Invalid custom voice selection')

    def with_response_language(self, code: str) -> CosyVoiceTTSClient:
        """Pin output language without changing the selected voice or its reference."""
        return replace(self, response_language=code)

    @classmethod
    def from_config(cls, config, **kwargs):
        public = config.memory_server_url.rstrip('/') + '/users/' + quote(config.memory_user_id, safe='') + '/inference/tts'
        key = config.memory_api_key if config.tts_server_url == public else ''
        if key and not public.startswith('https://'):
            raise ValueError('Public inference requires HTTPS')
        if kwargs.get('custom_voice_id') is not None and not key:
            raise ValueError('Custom voice requires the authenticated account endpoint')
        return cls(config.tts_server_url, expected_sample_rate=config.profile.sample_rate,
                   timeout_seconds=kwargs.get('timeout_seconds', config.tts_timeout_seconds), api_key=key,
                   tts_model=kwargs.get('tts_model', 'cosyvoice'),
                   response_language=kwargs.get('response_language', 'ko'),
                   custom_voice_id=kwargs.get('custom_voice_id'),
                   custom_voice_revision=kwargs.get('custom_voice_revision'))

    def auth_headers(self):
        return {'X-API-Key': self.api_key} if self.api_key else {}

    async def verify(self) -> dict[str, object]:
        return await asyncio.to_thread(self._get_health)

    async def stream_pcm(self, text: str, character_id: str = "study") -> AsyncIterator[bytes]:
        data = {"text": text, "character_id": character_id, "tts_model": self.tts_model}
        if self.tts_model != 'cosyvoice':
            data['response_language'] = self.response_language
        if self.custom_voice_id is not None:
            data.update(custom_voice_id=self.custom_voice_id, custom_voice_revision=self.custom_voice_revision)
        payload = json.dumps(
            data,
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

        lease = _ResponseLease()
        try:
            try:
                response = await asyncio.shield(_thread_io(lease.open, request, self.timeout_seconds))
            except HTTPError as exc:
                raise RuntimeError(f"TTS server request failed (HTTP {exc.code})") from None
            except URLError as exc:
                raise RuntimeError(f"TTS server connection failed: {exc}") from exc
            actual_model = response.headers.get('X-TTS-Model')
            # Legacy CosyVoice may omit the header; Qwen must never silently fall back.
            if actual_model != self.tts_model and not (actual_model is None and self.tts_model == 'cosyvoice'):
                raise TTSModelMismatchError('TTS response model does not match the selected model')
            if self.tts_model == 'qwen-1.7b':
                # Older gateways omit the engine header. An explicit engine must match.
                engine = response.headers.get('X-TTS-Engine')
                if engine is not None and engine != self.tts_model:
                    raise TTSModelMismatchError('TTS engine does not match the selected model')
            if self.tts_model != 'cosyvoice':
                language = response.headers.get('X-Response-Language')
                duplicates = (hasattr(response.headers, 'get_all') and
                              len(response.headers.get_all('X-Response-Language', [])) > 1)
                if duplicates or (language != self.response_language
                                  and not (language is None and self.response_language == 'ko')):
                    raise TTSModelMismatchError('TTS response language does not match the requested language')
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

            while True:
                chunk = await asyncio.shield(_thread_io(response.read, 8192))
                if not chunk:
                    break
                yield chunk
        finally:
            if lease.abandon():
                cleanup = _thread_io(lease.close)
                # asyncio.wait doesn't cancel its still-running thread task when
                # the budget expires. The owner callback consumes its completion.
                await asyncio.wait((cleanup,), timeout=_CLEANUP_WAIT_SECONDS)

    def _get_health(self) -> dict[str, object]:
        params = {'tts_model': self.tts_model}
        if self.custom_voice_id:
            params.update(custom_voice_id=self.custom_voice_id, custom_voice_revision=self.custom_voice_revision)
        query = '?' + urlencode(params) if self.custom_voice_id or self.tts_model == 'qwen-1.7b' else ''
        request = Request(
            url=f"{self.base_url}/health{query}",
            headers={"Accept": "application/json", "User-Agent": "MindmateTTSClient/1.0", **self.auth_headers()},
            method="GET",
        )
        try:
            with urlopen(request, timeout=min(self.timeout_seconds, 10.0)) as response:
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise RuntimeError('TTS health response exceeds the size limit')
                result = json.loads(raw.decode("utf-8"))
        except (HTTPError, URLError) as exc:
            raise RuntimeError(
                f"CosyVoice TTS server is not ready at {self.base_url}: {exc}"
            ) from exc
        if not isinstance(result, dict) or result.get("status") != "ready":
            raise RuntimeError('Unexpected TTS health response')
        if (self.tts_model == 'qwen-1.7b' and 'loaded_model' in result
                and result['loaded_model'] != self.tts_model):
            raise TTSModelMismatchError('Loaded TTS model does not match the selected model')
        return result
