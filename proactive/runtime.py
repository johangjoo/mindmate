"""One host-owned camera, cached server rules, and bounded VLM opportunities."""
import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import time

from proactive.client import CompanionClient, VLMClient
from proactive.policy import allowed, aware, reminder_text


def scene_distance(a,b):
    if not a or not b or len(a) != 64 or len(b) != 64:
        return 1.0
    return sum(abs(x-y) for x,y in zip(a,b))/(64*255)


@dataclass
class Offer:
    task: dict
    settings_version: int
    observed: float
    signature: list
    character_id: str
    scene_confirmed: bool = field(default=False, kw_only=True)


class ProactiveRuntime:
    def __init__(self, api, vlm, camera, ui, *, speak=False, clock=time.monotonic):
        self.api,self.vlm,self.camera,self.ui = api,vlm,camera,ui
        self.speak,self.clock = speak,clock
        self.snapshot = None
        self.fetched = -1e9
        self.server_at = None
        self.last_motion = -1e9
        self.offer = None
        self.pending = None
        self.task = None
        self.next_analysis = 0
        self.cooldown_until = 0
        self.followup_cooldown_until = 0
        self.exhibition_reset_id = None
        self.scene_epoch = 0
        self.last_signature = None
        self.validation_reason = None
        self._refresh_lock = asyncio.Lock()

    @classmethod
    def from_env(cls, config, camera, ui):
        from config import read_bool_env
        if not read_bool_env('MINDMATE_PROACTIVE_ENABLED',False):
            return None
        from urllib.parse import quote
        public = config.memory_server_url.rstrip('/')+'/users/'+quote(config.memory_user_id,safe='')+'/inference/vlm'
        url = os.environ.get('MINDMATE_VLM_SERVER_URL','').strip() or public
        key = config.memory_api_key if url == public else ''
        token = ''
        if not key:
            token_path = os.environ.get('MINDMATE_VLM_TOKEN_FILE','outputs/vlm/token.txt')
            token = Path(token_path).read_text(encoding='utf-8').strip()
        device = os.environ.get('MINDMATE_DEVICE_ID','mindmate-pi-prototype')
        if camera is None or not url or (not key and len(token)<24) or not config.memory_api_key:
            raise ValueError('proactive requires camera, VLM endpoint/token and memory authentication')
        return cls(CompanionClient(config.memory_server_url,config.memory_user_id,config.memory_api_key,device),
                   VLMClient(url,token,api_key=key),camera,ui,speak=read_bool_env('MINDMATE_PROACTIVE_SPEAK',False))

    def start(self):
        self.task = asyncio.create_task(self.run())

    def now(self):
        if self.server_at is None:
            raise ValueError('no server time')
        return self.server_at+timedelta(seconds=self.clock()-self.fetched)

    async def refresh(self):
        async with self._refresh_lock:
            started = self.clock()
            try:
                snap = await self.api.snapshot()
            except Exception:
                self.snapshot = None
                self.offer = None
                raise
            try:
                if self.clock()-started > 10:
                    raise ValueError('slow snapshot')
                settings = snap['settings']
                allowed(settings,aware(snap['server_time']))
                if not isinstance(snap['candidates'],list) or type(settings['settings_version']) is not int:
                    raise ValueError('invalid snapshot')
                # Exhibition staff can start the next visitor's round. Normal settings
                # edits retain the marker and must not cancel the device cooldown.
                reset_id = settings.get('exhibition_reset_id')
                if reset_id and reset_id != self.exhibition_reset_id:
                    self.exhibition_reset_id = reset_id
                    self.cooldown_until = 0
                    self.followup_cooldown_until = 0
                    self.next_analysis = 0
                    self.offer = None
                self.server_at = aware(snap['server_time'])
                self.fetched = started  # conservative: network time contributes to age
                self.snapshot = snap
            except Exception:
                self.snapshot = None
                self.offer = None
                raise

    def observe(self):
        if self.ui.state.get('pir') == 'motion':
            self.last_motion = self.clock()
        frame = self.camera.latest_frame()
        if frame:
            signature = frame['signature']
            if self.last_signature and scene_distance(signature,self.last_signature) > .08:
                self.scene_epoch += 1
                self.offer = None
            self.last_signature = signature
        return frame

    def gate(self, offer=None, *, playing=False):
        now = self.clock()
        frame = self.observe()
        if self.snapshot is None or now-self.fetched > 45:
            return '서버 확인 필요'
        if not allowed(self.snapshot['settings'],self.now()):
            return '허용시간 밖 또는 일시정지'
        if self.ui.state.get('pir') in ('off','error','starting') or now-self.last_motion > 600:
            return '움직임 대기'
        if not frame or not 0 <= now-frame['captured_at'] <= 2:
            return '카메라 확인 필요'
        if self.ui.state.get('pending_character_id'):
            return '캐릭터 전환 중'
        if offer:
            if self.ui.character_id != offer.character_id:
                return '캐릭터 변경'
            # Only the original VLM evidence expires. Pi and Studio check live
            # frames, presence, settings and the task before the first sample.
            if not playing and not offer.scene_confirmed:
                if not 0 <= now-offer.observed <= 20:
                    return '영상 판단 만료'
                if scene_distance(frame['signature'],offer.signature) > .08:
                    return '장면 변경'
                if getattr(self.camera,'last_scene_change',0) > offer.observed:
                    return '장면 변경'
            if self.snapshot['settings']['settings_version'] != offer.settings_version:
                return '설정 변경'
            if not any(self.identity(t)==self.identity(offer.task) for t in self.snapshot['candidates']):
                return '일정 변경 또는 만료'
            if self.kind(offer.task) not in ('reminder','followup'):
                return '지원하지 않는 알림'
            if (not playing and self.kind(offer.task)=='followup'
                    and any(self.kind(t)=='reminder' for t in self._candidate_tasks())):
                return '다가오는 일정 우선'
            if self.now() >= aware(offer.task['expires_at']):
                return '일정 만료'
        return None

    async def validate(self,offer, *, playing=False):
        try:
            await self.refresh()
            self.validation_reason = self.gate(offer,playing=playing)
        except Exception:
            self.validation_reason = '서버 확인 필요'
        return self.validation_reason is None

    def take_offer(self):
        offer,self.offer = self.offer,None
        if (not self.speak or not offer or self.ui.state.get('mode')!='idle'
                or self.gate(offer) or self.cooling_down(offer.task)):
            return None
        if getattr(self.ui, 'studio', False) is True or getattr(self, 'robot', False) is True:
            # The client clears pending immediately. Carry the decision on the
            # handed-off copy only; future candidates must pass the full gate.
            offer = replace(offer, scene_confirmed=True)
        self.pending = offer
        if self.kind(offer.task)=='followup':
            self.followup_cooldown_until = self.clock()+300
        else:
            self.cooldown_until = self.clock()+300
        return offer

    @staticmethod
    def kind(task):
        return task.get('kind','reminder')

    @classmethod
    def identity(cls, task):
        return task.get('task_id'),task.get('version'),cls.kind(task)

    def cooling_down(self, task):
        until = self.cooldown_until
        if self.kind(task)=='followup':
            until = max(until,self.followup_cooldown_until)
        return self.clock()<until

    def _candidate_tasks(self):
        tasks = [t for t in (self.snapshot or {}).get('candidates',[])
                 if self.kind(t) in ('reminder','followup') and not t.get('attempted')
                 and self.now()<aware(t['expires_at'])]
        return sorted(tasks,key=lambda t:(self.kind(t)=='followup',aware(t['expires_at']),t['task_id']))

    async def run(self):
        self.camera.start()
        try:
            while True:
                try:
                    self.observe()
                    if self.clock()-self.fetched >= 30 or self.snapshot is None:
                        await self.refresh()
                        await self.api.heartbeat(self.snapshot['settings']['settings_version'])
                    reason = self.gate()
                    tasks = self._candidate_tasks()
                    if not tasks:
                        reason = '알릴 일정 없음'
                    if self.ui.state.get('mode') != 'idle':
                        self.offer = None
                        reason = '대화 중'
                    if tasks and self.cooling_down(tasks[0]):
                        reason = '알림 간격 대기'
                    if reason:
                        self.offer = None
                        self.ui.update(proactive=reason)
                    elif self.clock()>=self.next_analysis:
                        frames = self.camera.frame_triplet()
                        if not frames:
                            self.ui.update(proactive='영상 10초 수집 중')
                        else:
                            epoch = self.scene_epoch
                            character = self.ui.character_id
                            version = self.snapshot['settings']['settings_version']
                            self.ui.update(proactive='휴식 여부 확인 중')
                            result = await self.vlm.infer(frames)
                            self.next_analysis = self.clock()+5
                            self.observe()
                            offer = Offer(tasks[0],version,frames[-1]['captured_at'],frames[-1]['signature'],character)
                            if result['allowed'] and epoch==self.scene_epoch and not self.gate(offer) and self.ui.state.get('mode')=='idle':
                                self.offer = offer
                                self.ui.update(proactive='알림 가능' if self.speak else '알림 가능 · 시험 모드',
                                               proactive_latency=round(result['latency_s'],2))
                            else:
                                self.offer = None
                                self.ui.update(proactive='집중·상황 변경으로 보류')
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.offer = None
                    self.ui.update(proactive='선제 알림 연결 확인 필요')
                    print('[proactive]',type(exc).__name__)  # no payload/keys/person data
                    await asyncio.sleep(5)
                await asyncio.sleep(.2)
        finally:
            self.offer = None

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        await asyncio.to_thread(self.camera.close)

    def text(self,offer):
        return reminder_text(offer.task,self.now())
