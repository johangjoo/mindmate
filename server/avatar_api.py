"""Authenticated avatar creation, selection and PNG delivery."""
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from server.avatar_service import AvatarError, AvatarService, MAX_UPLOAD_BYTES


def create_router(require_api_key, *, service=None):
    service = service or AvatarService()
    router = APIRouter(prefix='/users/{user_id}/avatars', tags=['avatars'],
                       dependencies=[Depends(require_api_key)])
    router.avatar_service = service
    router.add_event_handler('startup', service.start)
    router.add_event_handler('shutdown', service.shutdown)

    async def invoke(method, *args):
        try:
            await service.start()
            return await asyncio.to_thread(method, *args)
        except AvatarError as error:
            raise HTTPException(error.status_code, error.code) from None
        except OSError:
            raise HTTPException(503, 'avatar_storage_error') from None

    async def body(request, limit):
        length = request.headers.get('content-length')
        if length is not None:
            try:
                if int(length) < 0:
                    raise ValueError()
                if int(length) > limit:
                    raise HTTPException(413, 'upload_too_large')
            except ValueError:
                raise HTTPException(422, 'invalid_content_length') from None
        value = bytearray()
        async for chunk in request.stream():
            if len(value) + len(chunk) > limit:
                raise HTTPException(413, 'upload_too_large')
            value.extend(chunk)
        return bytes(value)

    def no_store(response):
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'

    @router.get('')
    async def listing(user_id: str, response: Response):
        no_store(response)
        return await invoke(service.list, user_id)

    @router.post('', status_code=202)
    async def upload(user_id: str, request: Request, response: Response, name: str = ''):
        no_store(response)
        image = await body(request, MAX_UPLOAD_BYTES)
        try:
            return await service.submit(user_id, name, image, request.headers.get('idempotency-key'))
        except AvatarError as error:
            raise HTTPException(error.status_code, error.code) from None
        except OSError:
            raise HTTPException(503, 'avatar_storage_error') from None

    # Static routes precede /{avatar_id}.
    @router.get('/current')
    async def current(user_id: str, response: Response):
        no_store(response)
        return await invoke(service.current, user_id)

    @router.put('/selection')
    async def selection(user_id: str, request: Request, response: Response):
        no_store(response)
        try:
            def unique_pairs(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError()
                    result[key] = value
                return result
            data = json.loads(await body(request, 4096), object_pairs_hook=unique_pairs)
        except (ValueError, UnicodeError):
            raise HTTPException(422, 'invalid_json') from None
        return await invoke(service.select, user_id, data)

    @router.get('/{avatar_id}')
    async def detail(user_id: str, avatar_id: str, response: Response):
        no_store(response)
        return {'avatar': await invoke(service.get, user_id, avatar_id)}

    @router.delete('/{avatar_id}')
    async def delete(user_id: str, avatar_id: str, response: Response):
        no_store(response)
        return await invoke(service.delete, user_id, avatar_id)

    @router.get('/{avatar_id}/assets/{frame}.png')
    async def asset(user_id: str, avatar_id: str, frame: str):
        content = await invoke(service.asset, user_id, avatar_id, frame)
        return Response(content, media_type='image/png', headers={
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})

    return router
