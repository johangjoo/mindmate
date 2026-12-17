"""Single loopback origin serves the React desk and its control WebSocket."""
import argparse
import asyncio
import base64
from contextlib import asynccontextmanager
import json
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pc_test_app.backend import Desk
from pc_test_app.response_language import LanguageError, parse_update
from pc_test_app.voice_library import VoiceLibraryError, MAX_AUDIO_BYTES


async def release_orphaned_session(desk, clients, *, disconnect_delay=3, session_timeout=8):
    """Release an abandoned viewer's devices without cancelling an ongoing save."""
    await asyncio.sleep(disconnect_delay)
    if not clients and desk.active:
        desk.record('화면','모든 창 연결 종료 · 마이크 세션 정리')
        await desk.end()
        session = desk.session_task
        try:
            try:
                await asyncio.wait_for(asyncio.shield(session), session_timeout)
            except TimeoutError:
                if not session.done():
                    if desk.ui.state['mode'] in ('saving', 'closing'):
                        await asyncio.shield(session)
                    else:
                        session.cancel()
                        await asyncio.shield(asyncio.gather(session, return_exceptions=True))
        except asyncio.CancelledError:
            # Reconnection cancels this waiter, never the session it observes.
            # A session cancelled by end() while connecting still needs cleanup.
            if asyncio.current_task().cancelling():
                raise
    if not clients:
        async with desk.command_lock:
            if not clients:
                await desk.stop_camera()


def create_app(desk=None, *, port=18768, configure=True):
    desk = desk or Desk()
    hosts = {f'127.0.0.1:{port}',f'localhost:{port}'}
    origins = {f'http://{host}' for host in hosts}
    clients = set()
    disconnect_job = None

    @asynccontextmanager
    async def lifespan(app):
        if configure:
            desk.configure()
            if desk.languages.client:
                desk.language_task = asyncio.create_task(desk.languages.poll(lambda: desk.viewers))
            await desk.restore_voice_library(restore_output=True)
            desk.start_reminders()
        try:
            yield
        finally:
            if disconnect_job:
                disconnect_job.cancel()
                await asyncio.gather(disconnect_job,return_exceptions=True)
            await desk.close()

    app = FastAPI(title='MindMate PC test desk',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.state.desk = desk

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        if request.headers.get('host') not in hosts:
            return JSONResponse({'error':'local only'},status_code=403)
        if request.headers.get('origin') and request.headers['origin'] not in origins:
            return JSONResponse({'error':'origin rejected'},status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'"
        return response

    @app.get('/health')
    def health():
        return {'app':'mindmate-pc-test-desk','status':'ready','diagnostic':desk.diagnostic}

    @app.get('/api/state')
    async def state():
        return desk.snapshot()

    @app.exception_handler(VoiceLibraryError)
    async def voice_error(request, exc):
        body = {'error': exc.code}
        if getattr(exc, 'creation_outcome', None) == 'not_submitted':
            body.update(creation_outcome='not_submitted', request_id=exc.request_id)
        return JSONResponse(body, status_code=exc.status)

    def voice_mutation(request):
        if request.headers.get('origin') not in origins:
            raise VoiceLibraryError('voice_origin_rejected', 403)
        if desk.active or desk.stopping:
            raise VoiceLibraryError('voice_conversation_active', 409)

    def voice_mode(request, *, extra=()):
        if set(request.query_params) - {'mode', *extra}:
            raise VoiceLibraryError('invalid_voice_request', 400)
        mode = request.query_params.get('mode', desk.conversation_mode)
        if mode not in ('realtime', 'live') or mode != desk.conversation_mode:
            raise VoiceLibraryError('voice_mode_mismatch', 409)
        return mode

    async def voice_body(request, limit):
        try:
            length = int(request.headers.get('content-length', '0'))
        except ValueError:
            raise VoiceLibraryError('invalid_voice_request', 400) from None
        if length < 0 or length > limit:
            raise VoiceLibraryError('voice_too_large', 413)
        chunks = bytearray()
        async for chunk in request.stream():
            chunks.extend(chunk)
            if len(chunks) > limit:
                raise VoiceLibraryError('voice_too_large', 413)
        return bytes(chunks)

    async def voice_json(request):
        if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
            raise VoiceLibraryError('invalid_voice_request', 400)
        try:
            value = json.loads(await voice_body(request, 16384))
        except (UnicodeError, json.JSONDecodeError):
            raise VoiceLibraryError('invalid_voice_request', 400) from None
        if not isinstance(value, dict):
            raise VoiceLibraryError('invalid_voice_request', 400)
        return value

    @app.post('/api/response-language')
    async def change_response_language(request: Request):
        if request.headers.get('origin') not in origins:
            return JSONResponse({'error': 'origin_rejected'}, status_code=403)
        if request.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
            return JSONResponse({'error': 'invalid'}, status_code=400)
        try:
            language, version = parse_update(await voice_body(request, 1024))
        except VoiceLibraryError as exc:
            return JSONResponse({'error': 'invalid'}, status_code=exc.status)
        except LanguageError:
            return JSONResponse({'error': 'invalid'}, status_code=400)
        try:
            await desk.languages.save(language, version)
        except LanguageError as exc:
            return JSONResponse({'error': exc.code}, status_code=409 if exc.code == 'conflict' else 503)
        return desk.languages.snapshot()

    @app.get('/api/voices')
    async def voice_list(request: Request):
        return await desk.voice_request('list', mode=voice_mode(request))

    @app.post('/api/voices', status_code=202)
    async def voice_upload(request: Request):
        voice_mutation(request)
        mode = voice_mode(request, extra=('name',))
        if 'name' not in request.query_params:
            raise VoiceLibraryError('invalid_voice_request', 400)
        audio = await voice_body(request, MAX_AUDIO_BYTES)
        return await desk.voice_request('upload', request.query_params['name'], audio, request.headers.get('content-type'), mode=mode)

    @app.put('/api/voices/selection')
    async def voice_select(request: Request):
        voice_mutation(request)
        mode = voice_mode(request)
        value = await voice_json(request)
        if value == {'voice_id': None}:
            value = None
        return await desk.voice_request('select', value, mode=mode)

    @app.get('/api/voices/{identifier}')
    async def voice_get(identifier: str, request: Request):
        return await desk.voice_request('get', identifier, mode=voice_mode(request))

    @app.patch('/api/voices/{identifier}')
    async def voice_transcript(identifier: str, request: Request):
        voice_mutation(request)
        mode = voice_mode(request)
        value = await voice_json(request)
        if set(value) != {'transcript'}:
            raise VoiceLibraryError('invalid_voice_request', 400)
        return await desk.voice_request('transcript', identifier, value['transcript'], mode=mode)

    @app.delete('/api/voices/{identifier}')
    async def voice_delete(identifier: str, request: Request):
        voice_mutation(request)
        return await desk.voice_request('delete', identifier, mode=voice_mode(request))

    @app.get('/api/live/voices')
    async def prompt_voice_list():
        return await desk.prompt_voice_request('list')

    @app.post('/api/live/voices', status_code=202)
    async def prompt_voice_create(request: Request):
        voice_mutation(request)
        return await desk.prompt_voice_request('create', await voice_json(request))

    @app.get('/api/live/voices/requests/{request_id}')
    async def prompt_voice_status(request_id: str):
        return await desk.prompt_voice_request('get_request', request_id)

    @app.delete('/api/live/voices/{identifier}')
    async def prompt_voice_delete(identifier: str, request: Request):
        voice_mutation(request)
        return await desk.prompt_voice_request('delete', identifier)

    @app.get('/api/camera.jpg')
    async def camera_preview():
        frame = desk.preview_frame()
        if frame is None:
            return Response(status_code=204)
        return Response(base64.b64decode(frame['jpeg']), media_type='image/jpeg')

    @app.get('/api/hand-preview')
    async def hand_preview():
        frame = desk.hand_preview()
        return Response(status_code=204) if frame is None else JSONResponse(frame)

    async def orphaned():
        await release_orphaned_session(desk, clients)

    @app.websocket('/ws')
    async def ws(socket: WebSocket):
        nonlocal disconnect_job
        if socket.headers.get('host') not in hosts or socket.headers.get('origin') not in origins:
            await socket.close(code=1008)
            return
        await socket.accept()
        if disconnect_job:
            disconnect_job.cancel()
        clients.add(socket)
        desk.viewers = len(clients)
        send_lock = asyncio.Lock()
        async def send(message):
            async with send_lock:
                await socket.send_json(message)
        async def publish():
            while True:
                await send(desk.snapshot())
                await asyncio.sleep(.2)
        async def commands():
            while True:
                raw = await socket.receive_text()
                try:
                    if len(raw)>4096:
                        raise ValueError('명령이 너무 길어요.')
                    message = json.loads(raw)
                    await desk.command(message)
                    await send(desk.snapshot())
                except (ValueError,TypeError):
                    await send({'type':'error','message':'현재 상태에서는 처리할 수 없어요. 연결과 선택을 확인해 주세요.'})
        tasks = [asyncio.create_task(publish()),asyncio.create_task(commands())]
        try:
            done,_ = await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect,RuntimeError):
            pass
        finally:
            clients.discard(socket)
            desk.viewers = len(clients)
            if not clients:
                desk.analysis.invalidate()
                disconnect_job = asyncio.create_task(orphaned())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)

    dist = Path(__file__).parent/'dist'
    if dist.is_dir():
        app.mount('/',StaticFiles(directory=dist,html=True),name='desk')
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=18768)
    args = parser.parse_args()
    import uvicorn
    uvicorn.run(create_app(port=args.port),host='127.0.0.1',port=args.port,
                access_log=False,ws_max_size=4096)


if __name__=='__main__':
    main()
