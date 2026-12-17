"""Authenticated public routes to fixed, private GPU backends."""
import asyncio
import io
import json
import os
from pathlib import Path
import re
import wave

import httpx
import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.responses import StreamingResponse
from starlette.background import BackgroundTask

from proactive.intent_protocol import MAX_REQUEST_BYTES, validate_frames
from proactive.benchmark_protocol import validate_benchmark_request
from server.vlm_worker import WorkerUnavailable, configured_mode
from server.voice_profiles import VoiceProfileError
from server.voice_previews import PreviewClips

PREVIEW_TEXT = '안녕하세요. 제 목소리를 들어 보세요.'
MAX_PREVIEW_AUDIO_BYTES = 24000 * 2 * 30
PREVIEW_TIMEOUT_SECONDS = 90
CLONE_ENGINE = 'qwen-1.7b'
CLONE_URL = 'http://127.0.0.1:18786'
# Preserve previously registered voice IDs. Only the selected engine is
# sent to the private backend, even when a client requests a legacy ID.
CLONE_MODEL_IDS = (CLONE_ENGINE, 'qwen-0.6b', 'voxcpm2')
TTS_MODEL_IDS = ('cosyvoice', *CLONE_MODEL_IDS)


def create_router(require_api_key, *, transport=None, worker=None, voice_service=None):
    router = APIRouter(prefix='/users/{user_id}/inference', tags=['inference'])
    locks = {'tts': asyncio.Lock(), 'vlm': asyncio.Lock()}
    previews = PreviewClips()

    def remote_vlm():
        try:
            return configured_mode() == 'worker'
        except ValueError:
            raise HTTPException(503, 'Vision service configuration invalid') from None

    async def remote_request(path, data):
        if worker is None:
            raise HTTPException(503, 'Vision worker not configured')
        try:
            code, body, elapsed = await worker.infer(path, data)
        except (WorkerUnavailable, OSError, ValueError, RuntimeError, asyncio.TimeoutError):
            raise HTTPException(503, 'Vision worker unavailable; check notebook server') from None
        if code != 200:
            raise HTTPException(code if code in (413, 422, 429, 503) else 502,
                                'Vision backend unavailable or request rejected')
        if path == '/v1/benchmark':
            body = dict(body, execution_backend='notebook', relay_s=elapsed)
        return body

    def authorize(user_id: str, _=Depends(require_api_key)):
        # The installed voice is personal. New accounts must not gain access implicitly.
        owners = os.getenv('MINDMATE_INFERENCE_USERS', '').split(',')
        if user_id not in {v.strip() for v in owners if v.strip()}:
            raise HTTPException(403, 'Inference access not enabled for this account')

    async def reference_for(user_id, voice_id, revision, model, *, current_only=False):
        if (model not in CLONE_MODEL_IDS or not isinstance(voice_id, str)
                or type(revision) is not int or revision < 1):
            raise HTTPException(422, 'Invalid custom voice selection')
        if voice_service is None:
            raise HTTPException(503, 'Voice registration service unavailable')
        try:
            return await asyncio.to_thread(voice_service.resolve_reference, user_id, voice_id, revision,
                                           current_only=current_only)
        except VoiceProfileError as exc:
            raise HTTPException(exc.status_code, exc.code) from None

    def upstream(kind):
        port = 18766 if kind == 'tts' else 18767
        url = os.getenv(f'MINDMATE_INTERNAL_{kind.upper()}_URL', f'http://127.0.0.1:{port}').rstrip('/')
        headers = {}
        if kind == 'vlm':
            try:
                token = Path(os.getenv('MINDMATE_INTERNAL_VLM_TOKEN_FILE', 'outputs/vlm/token.txt')).read_text().strip()
                if len(token) < 24:
                    raise ValueError('invalid token')
            except (OSError, ValueError):
                raise HTTPException(503, 'VLM not configured')
            headers['Authorization'] = 'Bearer ' + token
        return url, headers

    def client():
        return httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                 timeout=httpx.Timeout(90, connect=5), limits=httpx.Limits(max_connections=4))

    async def payload(request, limit):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > limit:
                raise HTTPException(413, 'Request too large')
        try:
            value = json.loads(data)
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (ValueError, UnicodeError):
            raise HTTPException(422, 'Invalid JSON object')

    def check_status(response):
        if response.status_code != 200:
            code = response.status_code if response.status_code in (413, 422, 429, 503) else 502
            raise HTTPException(code, 'Inference backend unavailable or request rejected')

    @router.get('/{kind}/health', dependencies=[Depends(require_api_key)])
    async def health(kind: str, user_id: str, custom_voice_id: str | None = None,
                     custom_voice_revision: int | None = None, tts_model: str = CLONE_ENGINE):
        if kind not in locks:
            raise HTTPException(404)
        custom = custom_voice_id is not None or custom_voice_revision is not None
        if custom:
            if kind != 'tts':
                raise HTTPException(422, 'Custom voices are only available for speech')
            await reference_for(user_id, custom_voice_id, custom_voice_revision, tts_model)
        else:
            authorize(user_id)
        if kind == 'vlm' and remote_vlm():
            state = worker.health() if worker is not None else {}
            if not state.get('connected'):
                raise HTTPException(503, 'Vision worker offline; start notebook server')
            return {k: state[k] for k in ('status', 'busy', 'backend', 'connected')}
        if kind == 'tts' and tts_model not in TTS_MODEL_IDS:
            raise HTTPException(422, 'Unknown voice model')
        cloning = kind == 'tts' and tts_model in CLONE_MODEL_IDS
        url, headers = (CLONE_URL, {}) if cloning else upstream(kind)
        try:
            async with client() as c:
                response = await c.get(url+'/health', headers=headers, timeout=5)
                check_status(response)
                data = response.json()
                if cloning and (not isinstance(data, dict) or data.get('loaded_model') != CLONE_ENGINE):
                    raise HTTPException(503, 'Voice engine unavailable')
                keys = ('status', 'model', 'model_source', 'sample_rate', 'characters', 'busy',
                        'warmed', 'loaded_model', 'secondary_model', 'loaded')
                return {k: data[k] for k in keys if k in data}
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, 'Inference backend unavailable')

    @router.post('/tts/v1/tts', dependencies=[Depends(require_api_key)])
    async def tts(user_id: str, request: Request):
        return await synthesize(user_id, await payload(request, 16000))

    def preview_session(request):
        sessions = request.headers.getlist('x-mindmate-preview-session')
        if not sessions:
            return None
        if len(sessions) != 1 or not re.fullmatch('[0-9a-f]{64}', sessions[0]):
            raise HTTPException(422, 'Invalid preview session')
        return sessions[0]

    @router.post('/tts/voices/{voice_id}/preview', dependencies=[Depends(require_api_key)])
    async def voice_preview(user_id: str, voice_id: str, request: Request, response: Response,
                            revision: int = Query(ge=1)):
        session = preview_session(request)
        response.headers['Cache-Control'] = 'private, no-store'
        async for chunk in request.stream():
            if chunk:
                raise HTTPException(422, 'Voice preview does not accept a body')
        async def disconnected():
            while (await request.receive())['type'] != 'http.disconnect':
                pass
        task = asyncio.create_task(synthesize(user_id, {'text': PREVIEW_TEXT, 'tts_model': CLONE_ENGINE,
                                      'custom_voice_id': voice_id, 'custom_voice_revision': revision}, preview=True))
        disconnect = asyncio.create_task(disconnected())
        try:
            finished, _ = await asyncio.wait((task, disconnect), timeout=PREVIEW_TIMEOUT_SECONDS,
                                             return_when=asyncio.FIRST_COMPLETED)
            if task in finished:
                return previews.issue(user_id, session, voice_id, revision, task.result())
            if disconnect in finished:
                raise HTTPException(499, 'Preview request disconnected')
            raise HTTPException(504, 'Voice preview timed out')
        finally:
            disconnect.cancel()
            task.cancel()
            await asyncio.gather(disconnect, task, return_exceptions=True)

    @router.get('/tts/voices/previews/{handle}', dependencies=[Depends(require_api_key)],
                response_class=Response, responses={200: {'content': {'audio/wav': {}}}})
    async def preview_audio(user_id: str, handle: str, request: Request):
        session = preview_session(request)
        missing = HTTPException(404, 'Voice preview unavailable', headers={'Cache-Control': 'private, no-store'})
        clip = previews.find(handle, user_id, session)
        if clip is None:
            raise missing
        try:
            await reference_for(user_id, clip.voice_id, clip.revision, CLONE_ENGINE, current_only=True)
        except HTTPException:
            previews.discard(handle)
            raise missing from None
        if previews.find(handle, user_id, session) is not clip:
            raise missing
        return Response(clip.wav, media_type='audio/wav', headers={'Cache-Control': 'private, no-store',
                        'X-Voice-ID': clip.voice_id, 'X-Voice-Revision': str(clip.revision),
                        'X-TTS-Model': CLONE_ENGINE, 'X-TTS-Engine': CLONE_ENGINE, 'X-Sample-Rate': '24000'})

    async def synthesize(user_id, data, *, preview=False):
        text = data.get('text')
        character = data.get('character_id', 'study')
        model = data.get('tts_model', CLONE_ENGINE)
        if model not in TTS_MODEL_IDS:
            raise HTTPException(422, 'Unknown voice model')
        language = data.get('response_language', 'ko')
        if language not in ('ko', 'ja', 'en', 'zh', 'auto') or (model == 'cosyvoice' and language != 'ko'):
            raise HTTPException(422, 'Unsupported response language')
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000 or character not in ('study', 'cooking'):
            raise HTTPException(422, 'Invalid text or character')
        custom = 'custom_voice_id' in data or 'custom_voice_revision' in data
        reference = None
        if custom:
            reference = await reference_for(user_id, data.get('custom_voice_id'),
                                            data.get('custom_voice_revision'), model, current_only=preview)
        else:
            authorize(user_id)
        body = {'text': text, 'character_id': character}
        if model == 'cosyvoice':
            url, headers = upstream('tts')
        else:
            url, headers = CLONE_URL, {}
            body['tts_model'] = CLONE_ENGINE
            if language != 'ko':
                body['response_language'] = language
        if reference is not None:
            body['voice_reference'] = reference
        lock = locks['tts']
        if lock.locked():
            raise HTTPException(503, 'Voice service busy; retry later')
        await lock.acquire()
        c = client()
        response = None
        try:
            response = await c.send(c.build_request('POST', url+'/v1/tts', headers=headers,
                                    json=body), stream=True)
            if reference is not None and response.status_code in (404, 409):
                raise HTTPException(response.status_code, 'Registered voice unavailable; refresh selection')
            check_status(response)
            if model != 'cosyvoice' and (response.headers.get('X-TTS-Model') != CLONE_ENGINE
                                        or response.headers.get('X-TTS-Engine') != CLONE_ENGINE):
                raise HTTPException(502, 'Unexpected voice model')
            if model != 'cosyvoice' and response.headers.get('X-Response-Language') != language:
                raise HTTPException(502, 'Unexpected response language')
            if reference is not None and (response.headers.get('X-Voice-ID') != reference['voice_id']
                    or response.headers.get('X-Voice-Revision') != str(reference['revision'])):
                raise HTTPException(502, 'Unexpected registered voice')
            if response.headers.get('X-Sample-Rate') != '24000':
                raise HTTPException(502, 'Invalid audio format')
        except BaseException as exc:
            try:
                if response is not None:
                    await response.aclose()
                await c.aclose()
            finally:
                lock.release()
            if isinstance(exc, httpx.HTTPError):
                raise HTTPException(503, 'Voice service unavailable') from None
            raise

        cleaned = False
        async def cleanup():
            nonlocal cleaned
            if cleaned:
                return
            cleaned = True
            with anyio.CancelScope(shield=True):
                try:
                    await response.aclose()
                    await c.aclose()
                finally:
                    lock.release()

        async def stream():
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await cleanup()
        response_headers = {'X-Sample-Rate': '24000', 'X-TTS-Model': model,
                            'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'}
        if model != 'cosyvoice':
            response_headers['X-TTS-Engine'] = CLONE_ENGINE
            response_headers['X-Response-Language'] = language
        if reference is not None:
            response_headers.update({'X-Voice-ID': reference['voice_id'],
                                     'X-Voice-Revision': str(reference['revision'])})
        if preview:
            # A complete WAV gives mobile players a reliable duration. Report a
            # truncated/failed upstream stream before returning successful audio.
            output = io.BytesIO()
            size = 0
            try:
                with wave.open(output, 'wb') as wav:
                    wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_PREVIEW_AUDIO_BYTES:
                            raise HTTPException(502, 'Voice preview exceeds duration limit')
                        wav.writeframesraw(chunk)
                if size == 0 or size % 2:
                    raise HTTPException(502, 'Invalid voice preview audio')
            except httpx.HTTPError:
                raise HTTPException(503, 'Voice preview unavailable') from None
            finally:
                await cleanup()
            return output.getvalue()
        return StreamingResponse(stream(), background=BackgroundTask(cleanup),
                                 media_type='application/octet-stream', headers=response_headers)

    @router.post('/vlm/v1/intent', dependencies=[Depends(authorize)])
    async def intent(request: Request):
        data = await payload(request, MAX_REQUEST_BYTES)
        try:
            rid = data['request_id']
            if not isinstance(rid, str) or not 1 <= len(rid) <= 80:
                raise ValueError()
            validate_frames(data['frames'])
        except (KeyError, ValueError, TypeError):
            raise HTTPException(422, 'Invalid observation')
        remote = remote_vlm()
        if not remote:
            url, headers = upstream('vlm')
        lock = locks['vlm']
        if lock.locked():
            raise HTTPException(503, 'Vision service busy; retry later')
        async with lock:
            if remote:
                return await remote_request('/v1/intent', {'request_id': rid, 'frames': data['frames']})
            try:
                async with client() as c:
                    response = await c.post(url+'/v1/intent', headers=headers,
                                            json={'request_id': rid, 'frames': data['frames']})
                    check_status(response)
                    result = response.json()
                    if len(response.content) > 65536:
                        raise ValueError()
                    return result
            except (httpx.HTTPError, ValueError):
                raise HTTPException(503, 'Vision service unavailable')
    @router.post('/vlm/v1/benchmark', dependencies=[Depends(authorize)])
    async def benchmark(request: Request):
        data = await payload(request, MAX_REQUEST_BYTES)
        try:
            validate_benchmark_request(data)
        except (KeyError, ValueError, TypeError):
            raise HTTPException(422, 'Invalid benchmark observation')
        remote = remote_vlm()
        if not remote:
            url, headers = upstream('vlm')
        lock = locks['vlm']
        if lock.locked():
            raise HTTPException(503, 'Vision service busy; retry later')
        async with lock:
            if remote:
                return await remote_request('/v1/benchmark', data)
            try:
                async with client() as c:
                    response = await c.post(url+'/v1/benchmark', headers=headers, json=data)
                    check_status(response)
                    if len(response.content) > 65536:
                        raise ValueError()
                    return response.json()
            except (httpx.HTTPError, ValueError):
                raise HTTPException(503, 'Vision benchmark unavailable')
    return router
