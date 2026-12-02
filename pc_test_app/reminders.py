"""Real server/voice reminder flow with explicitly simulated PC sensors."""
import asyncio
import time
from proactive.client import CompanionClient
from proactive.policy import allowed, aware, task_window
from proactive.runtime import ProactiveRuntime, Offer


def offer_kind(task):
    return task.get('kind','reminder') if isinstance(task,dict) else None


def offer_identity(task):
    kind=offer_kind(task)
    if (kind not in ('reminder','followup') or type(task.get('task_id')) is not int
            or not isinstance(task.get('version'),str) or not task['version']):
        return None
    return task['task_id'],task['version'],kind


def live_candidate(task, now):
    if offer_identity(task) is None:
        return False
    try:
        return aware(task['reminder_start_at']) <= now < aware(task['expires_at'])
    except (KeyError,ValueError,TypeError,AttributeError):
        return False


class DeskReminders(ProactiveRuntime):
    def __init__(self, desk, api):
        super().__init__(api,None,None,desk.ui,speak=True)
        self.desk = desk
        self.enabled = True
        self.decision = '서버 Task·허용시간 확인 중'
        self.tasks = []
        self.deliveries = []
        self.next_start = 0
        self.next_followup_start = 0
        self.heartbeat_at = -1e9

    def gate(self, offer=None, *, playing=False):
        if not self.enabled:
            return '자동 알림 꺼짐'
        if not self.desk.viewers:
            return 'PC 시험 화면 연결 대기'
        if self.snapshot is None or self.clock()-self.fetched > 15:
            return '서버 확인 필요'
        if not allowed(self.snapshot['settings'],self.now()):
            return '사용자 허용시간 밖 또는 일시정지'
        if not self.desk.present:
            return 'PIR 없음 · 보류'
        if not playing and self.desk.scene != 'rest':
            return '공부 중 · 보류'
        if offer:
            identity=offer_identity(offer.task)
            if identity is None:
                return '지원하지 않는 알림'
            if offer.character_id != self.ui.character_id:
                return '캐릭터 변경'
            if offer.settings_version != self.snapshot['settings']['settings_version']:
                return '설정 변경'
            if not any(offer_identity(t)==identity and live_candidate(t,self.now())
                       for t in self.snapshot['candidates']):
                return '일정 변경 또는 만료'
            if not live_candidate(offer.task,self.now()):
                return '일정 만료'
            if (identity[2]=='followup' and not playing
                    and any(offer_kind(t)=='reminder' and live_candidate(t,self.now()) and not t.get('attempted')
                            for t in self.snapshot['candidates'])):
                return '다가오는 일정 알림 우선'
        return None

    async def cycle(self):
        await self.refresh()
        if self.clock()-self.heartbeat_at >= 20:
            await self.api.heartbeat(self.snapshot['settings']['settings_version'])
            self.heartbeat_at = self.clock()
        tasks, deliveries = await asyncio.gather(
            self.api.call('/future-tasks?limit=500'),self.api.call('/reminder-deliveries'))
        upcoming = []
        for task in tasks:
            try:
                if task_window(task)[1] > self.now():
                    upcoming.append({k:task.get(k) for k in ('task_id','title','due_date','reminder_not_before','delete_after_delivery')})
            except (ValueError,TypeError,KeyError):
                continue
        self.tasks,self.deliveries = upcoming,deliveries[:10]
        self.decision = self.gate() or '알릴 일정 대기'
        if self.desk.active:
            self.decision = '대화 중 · 추가 알림 보류'
            return
        if self.gate():
            return
        # Purpose-specific expiry/attempts are authoritative server decisions.
        # Stable sorting retains the server's order within each purpose.
        candidates = sorted((t for t in self.snapshot['candidates']
                             if live_candidate(t,self.now()) and not t.get('attempted')),
                            key=lambda t:offer_kind(t)=='followup')
        if not candidates:
            return
        if self.desk.output != 'cosyvoice_tts':
            self.decision = '자동 알림: CosyVoice 출력 필요'
            return
        is_followup=offer_kind(candidates[0])=='followup'
        next_start=self.next_followup_start if is_followup else self.next_start
        if self.clock() < next_start:
            self.decision = '연결 재시도 대기'
            return
        if is_followup:
            self.next_followup_start=self.clock()+60
        else:
            self.next_start=self.clock()+60
        offer = Offer(candidates[0],self.snapshot['settings']['settings_version'],self.clock(),[],self.ui.character_id)
        self.decision = '조건 충족 · 후속 질문 준비' if offer_kind(offer.task)=='followup' else '조건 충족 · 알림 준비'
        self.desk.record('알림','시간·PIR·휴식·Task 조건 충족 · 음성 연결')
        self.desk.start_session(offer)

    async def run(self):
        while True:
            try:
                await self.cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.snapshot = None
                self.decision = 'Task·설정 서버 연결 확인 필요'
                if not self.desk.logs or self.desk.logs[-1]['message'] != self.decision:
                    self.desk.record('알림',self.decision)
            await asyncio.sleep(3)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)


def configured(desk):
    c = desk._config
    return DeskReminders(desk,CompanionClient(c.memory_server_url,c.memory_user_id,c.memory_api_key,
                                           'pc-test-'+c.memory_user_id,device_name='MindMate PC 테스트'))
