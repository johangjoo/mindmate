"""Single loopback origin serves the React desk and its control WebSocket."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import base64
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pc_test_app.backend import Desk


async def release_orphaned_session(desk, has_clients, *, grace_seconds=3, drain_seconds=8):
    await asyncio.sleep(grace_seconds)
    if not has_clients() and desk.active:
        desk.record('화면','모든 창 연결 종료 · 마이크 세션 정리')
        try:
            await desk.end()
            try:
                await asyncio.wait_for(asyncio.shield(desk.session_task),drain_seconds)
            except TimeoutError:
                if desk.active and desk.ui.state['mode']=='saving':
                    # Audio has already stopped. Finish the pending save, then
                    # close the camera only if no viewer returned meanwhile.
                    await asyncio.shield(desk.session_task)
                elif desk.active:
                    desk.session_task.cancel()
                    await asyncio.gather(desk.session_task,return_exceptions=True)
        except asyncio.CancelledError:
            # Reconnection cancels this cleanup; end() can instead cancel only
            # the connecting child session, which still needs camera cleanup.
            if asyncio.current_task().cancelling():
                raise
    if not has_clients() and not desk.active:
        await desk.close_camera()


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
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'"
        return response

    @app.get('/health')
    def health():
        return {'app':'mindmate-pc-test-desk','status':'ready'}

    @app.get('/api/state')
    def state():
        return desk.snapshot()

    @app.get('/api/camera.jpg')
    def camera_preview():
        frame = desk.preview_frame()
        if frame is None:
            return Response(status_code=204)
        return Response(base64.b64decode(frame['jpeg']),media_type='image/jpeg')

    async def orphaned():
        await release_orphaned_session(desk,lambda:bool(clients))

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
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            clients.discard(socket)
            desk.viewers = len(clients)
            if not clients:
                disconnect_job = asyncio.create_task(orphaned())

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
