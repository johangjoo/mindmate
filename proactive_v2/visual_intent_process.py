"""공유 이미지 세 장을 격리 GPU worker에 전달한다. 카메라/마이크를 직접 열지 않는다."""
import asyncio
import base64
from collections import deque
from dataclasses import replace
from datetime import datetime,timezone
import json
import os
import subprocess
import threading
from uuid import uuid4

from .intent_protocol import POLICIES

# V1 공용 모듈 재사용. mindmate 패키지 실행(main.py 패키지 모드)과 프로젝트 루트 실행을 모두 지원한다.
if __package__.startswith('mindmate.'):
    from ..proactive_v1.clock import utc
    from ..proactive_v1.vlm_config import VLMSettings
    from ..proactive_v1.vlm_process import ROOT,VLMProcess,VLMWorkerError
else:
    from proactive_v1.clock import utc
    from proactive_v1.vlm_config import VLMSettings
    from proactive_v1.vlm_process import ROOT,VLMProcess,VLMWorkerError


class B10FrameBuffer:
    def __init__(self,window_seconds: float = 10,*,sampling: str = 'uniform') -> None:
        if window_seconds not in (5,10):raise ValueError('window must be 5 or 10 seconds')
        if sampling not in ('uniform','recent'):raise ValueError('sampling must be uniform or recent')
        self.window_seconds=window_seconds;self.sampling=sampling
        self.frames=deque(maxlen=64);self.lock=threading.Lock()

    def publish(self,image,captured_at: datetime,*,valid: bool = True) -> None:
        with self.lock:
            at=utc(captured_at)
            if image is None or not valid:self.frames.clear();return
            if self.frames and at<=self.frames[-1][1]:return
            # .5초 하한은 실제 .215초 센서에서 .645초로 양자화되어 ±.25초 선택을 굶긴다.
            if self.frames and (at-self.frames[-1][1]).total_seconds()<.2:return
            self.frames.append((image.copy(),at))
            while len(self.frames)>1 and (at-self.frames[0][1]).total_seconds()>self.window_seconds+.5:
                self.frames.popleft()

    def diagnostic(self,now: datetime) -> dict:
        with self.lock:
            if not self.frames:return dict(samples=0,reason='empty_history')
            current=self.frames[-1][1].timestamp()
            offsets=(-self.window_seconds,-1 if self.sampling=='recent' else -self.window_seconds/2,0)
            errors=[min(abs(at.timestamp()-current-offset) for _,at in self.frames) for offset in offsets]
            age=(utc(now)-self.frames[-1][1]).total_seconds()
            return dict(samples=len(self.frames),span_seconds=current-self.frames[0][1].timestamp(),
                newest_age_seconds=age,offset_errors_seconds=errors,
                reason='stale' if not 0<=age<=2 else 'offset_gap' if max(errors)>.25 else None)

    def latest(self,now: datetime) -> list[dict] | None:
        with self.lock:
            if not self.frames or not 0<=(utc(now)-self.frames[-1][1]).total_seconds()<=2:return None
            current=self.frames[-1][1].timestamp();selected=[]
            middle=-1 if self.sampling=='recent' else -self.window_seconds/2
            for offset in (-self.window_seconds,middle,0):
                frame=min(self.frames,key=lambda item:abs(item[1].timestamp()-current-offset))
                if abs(frame[1].timestamp()-current-offset)>.25:return None
                selected.append(dict(image=frame[0].copy(),timestamp=frame[1].timestamp()))
            return selected


class VisualIntentProcess(VLMProcess):
    def __init__(self,settings: VLMSettings | None = None,*,decision_policy: str = 'rest_only') -> None:
        if decision_policy not in POLICIES:raise ValueError('invalid decision policy')
        self.decision_policy=decision_policy
        config=settings or replace(VLMSettings(),max_pixels=262144,max_new_tokens=640)
        if config.quantization!='nf4' or not 65536<=config.max_pixels<=262144 or not 128<=config.max_new_tokens<=640:
            raise ValueError('Visual Intent requires nf4, pixels 65536..262144, tokens 128..640')
        super().__init__(config)

    def start(self) -> None:
        with self._lifecycle:
            if self._closed.is_set():raise RuntimeError('worker_closed')
            if self.process is not None:raise RuntimeError('worker_already_started')
            env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',
                     PYTHONPATH=str(ROOT/'proactive_v1/runtime/vlm-deps'))
            directory=ROOT/'proactive_v1/runtime/visual-intent'
            directory.mkdir(parents=True,exist_ok=True)
            env['TEMP']=env['TMP']=str(directory)
            self._log=(directory/'worker.log').open('a',encoding='utf-8')
            options=json.dumps(dict(max_pixels=self.settings.max_pixels,max_new_tokens=self.settings.max_new_tokens,
                                    decision_policy=self.decision_policy))
            self.process=subprocess.Popen([str((ROOT/self.settings.python_executable).resolve()),'-m','proactive_v2.visual_intent_worker',options],
                cwd=ROOT,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self._log,
                text=True,encoding='utf-8',bufsize=1,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self._reader=threading.Thread(target=self._read,args=(self.process,),daemon=True,name='VisualIntentProtocol')
            self._reader.start()
        response=self._receive(self.settings.load_timeout_seconds)
        if response.get('type')!='ready':raise VLMWorkerError(response.get('error','worker_not_ready'))
        self.metadata=response['metadata']

    def _infer(self,frames: list[dict]) -> dict:
        from experiments.activity_recognition.vlm_ab.root_cause_backend import image_content
        image_content(frames)
        if len(frames)!=3:raise ValueError('three frames required')
        request_id=uuid4().hex;payload=[]
        for frame in frames:
            if 'image' in frame:
                import cv2
                ok,encoded=cv2.imencode('.png',frame['image'])
                if not ok:raise ValueError('image_encode_failed')
                payload.append(dict(timestamp=frame['timestamp'],png=base64.b64encode(encoded).decode('ascii')))
            else:
                payload.append({k:frame[k] for k in ('_path','timestamp','sha256')})
        line=json.dumps(dict(id=request_id,frames=payload))+'\n'
        if len(line.encode('utf-8'))>8*1024*1024:raise ValueError('request_too_large')
        with self._lifecycle:
            if self._closed.is_set() or self.process is None:raise RuntimeError('worker_closed')
            if self._writer is not None and self._writer.is_alive():raise RuntimeError('worker_busy')
            self._writer=threading.Thread(target=self._write,args=(self.process,line),daemon=True,name='VisualIntentInput')
            self._writer.start()
        response=self._receive(self.settings.inference_timeout_seconds)
        if response.get('type')!='result' or response.get('id')!=request_id:
            raise VLMWorkerError(response.get('error','worker_mismatched_result'))
        return response

    async def infer_async(self,frames: list[dict]) -> dict:
        return await asyncio.to_thread(self.infer,frames)


class VisualIntentCoordinator:
    """추론 실패 시 과거 ASK를 폐기한다. 호스트 센서 입력과 GPU 출력을 연결한다."""
    def __init__(self,worker: VisualIntentProcess,bridge) -> None:
        self.worker,self.bridge=worker,bridge

    def analyze(self,frames: list[dict]) -> dict:
        try:
            result=self.worker.infer(frames)
            if result.get('error') or result.get('hit_token_limit'):raise RuntimeError('invalid_model_result')
            self.bridge.model_ready=True
            at=datetime.fromtimestamp(frames[-1]['timestamp'],tz=timezone.utc)
            self.bridge.accept(result['raw'],at,{k:result.get(k) for k in ('latency_s','output_tokens','issues','input_images')})
            return result
        except Exception:
            self.bridge.model_ready=False;self.bridge.invalidate('model_failure')
            raise

    async def analyze_async(self,frames: list[dict]) -> dict:
        return await asyncio.to_thread(self.analyze,frames)
