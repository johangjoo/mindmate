"""Offline browser fixture only; production launcher never imports this module."""
import asyncio
import os
from fastapi.staticfiles import StaticFiles
from pc_test_app.backend import Desk
from pc_test_app.server import create_app


async def fake_session(desk):
    await asyncio.sleep(.15)
    desk.ui.update(mode='speaking')
    while True:
        if desk.gesture.take_stop():
            desk.ui.update(mode='listening')
            desk.record('시험','모의 음성 중단')
        if not desk.control.empty():
            desk.control.get_nowait()
            return
        await asyncio.sleep(.02)


desk=Desk(session_runner=fake_session)
desk.config_ready=True
desk.record('브라우저 검사','음성 엔진도 모의로 실행 중 · 운영 앱과 구별')
app=create_app(desk,port=18769,configure=False)
if os.getenv('MINDMATE_TEST_DIST'):
    # Test-only assets: never replace the running notebook's production dist.
    app.router.routes[:] = [r for r in app.router.routes if getattr(r, 'name', '') != 'desk']
    app.mount('/', StaticFiles(directory=os.environ['MINDMATE_TEST_DIST'], html=True), name='desk')

if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=18769,access_log=False)
