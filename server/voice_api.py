"""Authenticated voice reference management; uploaded bytes never enter a prompt."""
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from server.voice_profiles import VoiceService, VoiceProfileError
from server.voice_transcription import MAX_UPLOAD_BYTES


def create_router(require_api_key, *, service=None):
    service = service or VoiceService()
    router = APIRouter(prefix='/users/{user_id}/voices', tags=['voices'], dependencies=[Depends(require_api_key)])
    router.voice_service = service
    router.add_event_handler('startup', service.start)
    router.add_event_handler('shutdown', service.shutdown)

    async def invoke(method, *args):
        try:
            return await asyncio.to_thread(method, *args)
        except VoiceProfileError as error:
            raise HTTPException(error.status_code, error.code) from None
        except OSError:
            raise HTTPException(503, 'voice_storage_error') from None

    async def read_body(request, limit):
        value = request.headers.get('content-length')
        if value is not None:
            try:
                if int(value) < 0:
                    raise ValueError()
                if int(value) > limit:
                    raise HTTPException(413, 'upload_too_large')
            except ValueError:
                raise HTTPException(422, 'invalid_content_length') from None
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                raise HTTPException(413, 'upload_too_large')
            data.extend(chunk)
        return bytes(data)

    async def json_body(request):
        try:
            def pairs(values):
                result = {}
                for key, value in values:
                    if key in result:
                        raise ValueError()
                    result[key] = value
                return result
            value = json.loads(await read_body(request, 12000), object_pairs_hook=pairs)
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (ValueError, UnicodeError):
            raise HTTPException(422, 'invalid_json') from None

    @router.get('')
    async def listing(user_id: str, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        await service.start()
        return await invoke(service.list, user_id)

    @router.post('', status_code=202)
    async def upload(user_id: str, request: Request, name: str = ''):
        audio = await read_body(request, MAX_UPLOAD_BYTES)
        try:
            return await service.submit(user_id, name, audio)
        except VoiceProfileError as error:
            raise HTTPException(error.status_code, error.code) from None
        except OSError:
            raise HTTPException(503, 'voice_storage_error') from None

    @router.put('/selection')
    async def selection(user_id: str, request: Request):
        data = await json_body(request)
        if data == {'voice_id': None}:
            data = None
        return {'selection': await invoke(service.select, user_id, data)}

    @router.get('/preferences')
    async def preferences(user_id: str, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        return await invoke(service.preferences, user_id)

    @router.put('/preferences')
    async def save_preferences(user_id: str, request: Request, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        return await invoke(service.save_preferences, user_id, await json_body(request))

    @router.get('/{voice_id}')
    async def detail(user_id: str, voice_id: str):
        return await invoke(service.get, user_id, voice_id)

    @router.patch('/{voice_id}')
    async def confirm(user_id: str, voice_id: str, request: Request, require_unselected: bool = False):
        data = await json_body(request)
        if set(data) != {'transcript'}:
            raise HTTPException(422, 'invalid_transcript')
        return await invoke(service.confirm, user_id, voice_id, data['transcript'], require_unselected)

    @router.delete('/{voice_id}')
    async def delete(user_id: str, voice_id: str, require_unselected: bool = False):
        await invoke(service.delete, user_id, voice_id, require_unselected)
        return {'deleted': True, 'selection': await invoke(service.get_selection, user_id)}

    return router
