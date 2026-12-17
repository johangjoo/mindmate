"""Offline browser fixture only; production launcher never imports this module."""
import asyncio
import base64
import io
import time
from PIL import Image
from pc_test_app.backend import Desk, SimulatedGesture
from pc_test_app.server import create_app
from memory_server_client import MemoryProcessingError, MemoryServerHTTPError

SID='12345678-1234-4567-8123-123456789012'
COUNTS=dict(created=1,updated=0,cancelled=0,completed=0,duplicates=0,stale=0)


class FakeMemory:
    def __init__(self, scenario):
        self.scenario=scenario
    async def save_session(self, turns, **kwargs):
        await asyncio.sleep(.2)
        task=dict(status='done',remaining=0,processed=[dict(status='done',processed=True,session_id=SID,result=COUNTS)])
        if self.scenario=='memory_failed':
            raise MemoryProcessingError(SID,MemoryServerHTTPError(502,dict(task_processing=task)))
        return dict(session_id=SID,extract_result=dict(status='waiting',pending_count=1,task_processing=task))
    async def get_task_processing_status(self, **kwargs):
        raise AssertionError('Matching fixture receipt must avoid status lookup')


async def fake_session(desk):
    await asyncio.sleep(.15)
    desk.ui.update(mode='speaking')
    while True:
        if desk.gesture.take_stop():
            desk.ui.update(mode='listening')
            desk.record('시험','모의 음성 중단')
        if not desk.control.empty():
            desk.control.get_nowait()
            await desk.save_conversation(FakeMemory(desk.save_scenario),[dict(role='user',text='합성 시험')],
                                         enabled=desk._session_save_enabled)
            return
        await asyncio.sleep(.02)


class FakeCamera(SimulatedGesture):
    def __init__(self):
        super().__init__()
        self.hand_enabled=False
        buffer=io.BytesIO()
        Image.new('RGB',(640,480),(60,85,73)).save(buffer,format='JPEG')
        self.jpeg=base64.b64encode(buffer.getvalue()).decode()
    def latest_frame(self):
        return dict(captured_at=time.monotonic(),jpeg=self.jpeg)
    def frames_after(self,since):
        now=time.monotonic()
        return [dict(captured_at=since+.01+offset,timestamp=1000+offset,jpeg=self.jpeg)
                for offset in [i*.2 for i in range(55)] if since+.01+offset<=now]
    def set_hand_enabled(self,enabled):
        self.hand_enabled=enabled
        self.clear()


class FakeVLM:
    async def infer(self,frames):
        assert [f['timestamp'] for f in frames]==[1000,1005,1010]
        await asyncio.sleep(.45)
        return dict(valid=True, allowed=True, generation_s=.31, issues=[],
                    prediction=dict(attention='CASUAL',now='playing video game',score=.8))


class BrowserDesk(Desk):
    async def set_camera_source(self,source,index=0):
        if self.active:
            raise ValueError('Active session')
        self.scene_trial.reset()
        self.gesture.close()
        self.gesture=FakeCamera() if source=='real' else SimulatedGesture()
        self.camera_source,self.camera_index=source,index


desk=BrowserDesk(session_runner=fake_session)
class FakeLanguages:
    async def save(self, code, version):
        assert version == desk.ui.state['language_version']
        desk.ui.update(response_language=code, language_version=version+1)
    async def close(self):
        pass

desk.languages=FakeLanguages()
desk.ui.update(response_language='ko', language_version=0, language_ready=True)
desk.save_scenario='waiting'
desk.config_ready=True
desk.scene_trial.client_factory=lambda _:FakeVLM()
desk.record('브라우저 검사','음성 엔진도 모의로 실행 중 · 운영 앱과 구별')
app=create_app(desk,port=18769,configure=False)


@app.post('/_test/save-scenario/{scenario}')
def save_scenario(scenario: str):
    assert scenario in ('waiting','memory_failed')
    desk.save_scenario=scenario
    return {'ok':True}


# The production app's catch-all static mount must follow this fixture-only route.
app.router.routes.insert(0,app.router.routes.pop())

if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=18769,access_log=False)
