"""Authenticated public routes to fixed, private GPU backends."""
import asyncio
import json
import os
from pathlib import Path

import httpx
import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.responses import StreamingResponse
from starlette.background import BackgroundTask

from proactive.intent_protocol import MAX_REQUEST_BYTES, validate_frames


def create_router(require_api_key, *, transport=None):
    router = APIRouter(prefix='/users/{user_id}/inference', tags=['inference'])
    locks = {'tts': asyncio.Lock(), 'vlm': asyncio.Lock()}

    def authorize(user_id: str, _=Depends(require_api_key)):
        # The installed voice is personal. New accounts must not gain access implicitly.
        owners = os.getenv('MINDMATE_INFERENCE_USERS', '').split(',')
        if user_id not in {v.strip() for v in owners if v.strip()}:
            raise HTTPException(403, 'Inference access not enabled for this account')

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

    @router.get('/{kind}/health', dependencies=[Depends(authorize)])
    async def health(kind: str):
        if kind not in locks:
            raise HTTPException(404)
        url, headers = upstream(kind)
        try:
            async with client() as c:
                response = await c.get(url+'/health', headers=headers, timeout=5)
                check_status(response)
                data = response.json()
                keys = ('status', 'model', 'model_source', 'sample_rate', 'characters', 'busy')
                return {k: data[k] for k in keys if k in data}
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, 'Inference backend unavailable')

    @router.post('/tts/v1/tts', dependencies=[Depends(authorize)])
    async def tts(request: Request):
        data = await payload(request, 16000)
        text = data.get('text')
        character = data.get('character_id', 'study')
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000 or character not in ('study', 'cooking'):
            raise HTTPException(422, 'Invalid text or character')
        url, headers = upstream('tts')
        lock = locks['tts']
        if lock.locked():
            raise HTTPException(503, 'Voice service busy; retry later')
        await lock.acquire()
        c = client()
        response = None
        try:
            response = await c.send(c.build_request('POST', url+'/v1/tts', headers=headers,
                                    json={'text': text, 'character_id': character}), stream=True)
            check_status(response)
            if response.headers.get('X-Sample-Rate') != '24000':
                raise HTTPException(502, 'Invalid audio format')
        except BaseException as exc:
            if response is not None:
                await response.aclose()
            await c.aclose()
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
        return StreamingResponse(stream(), background=BackgroundTask(cleanup), media_type='application/octet-stream', headers={
            'X-Sample-Rate': '24000', 'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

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
        url, headers = upstream('vlm')
        lock = locks['vlm']
        if lock.locked():
            raise HTTPException(503, 'Vision service busy; retry later')
        async with lock:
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
    return router
