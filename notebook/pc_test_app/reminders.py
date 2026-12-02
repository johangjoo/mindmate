"""Real server/voice reminder flow with explicitly simulated PC sensors."""
import asyncio
import time
from proactive.client import CompanionClient
from proactive.policy import allowed, aware, task_window
from proactive.runtime import ProactiveRuntime, Offer


def _identity(task):
    if not isinstance(task, dict):
        return None
    kind = task.get('kind', 'reminder')
    task_id, version = task.get('task_id'), task.get('version')
    if (kind not in ('reminder', 'followup') or type(task_id) not in (int, str)
            or isinstance(task_id, str) and not task_id.strip()
            or not isinstance(version, str) or not version):
        return None
    return task_id, version, kind


def _candidate_window(task, now):
    try:
        if task.get('kind', 'reminder') == 'followup' and 'reminder_start_at' not in task:
            return False
        return (now < aware(task['expires_at']) and
                ('reminder_start_at' not in task or now >= aware(task['reminder_start_at'])))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def _candidates(snapshot, now):
    rows = [task for task in snapshot['candidates'] if _identity(task) is not None
            and not task.get('attempted') and _candidate_window(task, now)]
    return sorted(rows, key=lambda task: (task.get('kind', 'reminder') == 'followup',
                                         aware(task['expires_at'])))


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
        if self.desk.diagnostic:
            return '노트북 진단 · 자동 알림 꺼짐'
        if not self.enabled:
            return '자동 알림 꺼짐'
        if getattr(self.desk, 'manual_start_pending', False):
            return '대화 시작 중 · 추가 알림 보류'
        if getattr(self.desk, 'voice_operation', False):
            return '목소리 설정 중 · 추가 알림 보류'
        if not self.desk.viewers:
            return 'PC 시험 화면 연결 대기'
        if self.snapshot is None or self.clock()-self.fetched > 15:
            return '서버 확인 필요'
        if not allowed(self.snapshot['settings'],self.now()):
            return '사용자 허용시간 밖 또는 일시정지'
        if not self.desk.present:
            return 'PIR 없음 · 보류'
        if not playing:
            if self.desk.camera_source == 'real':
                reason = self.desk.analysis.action_gate()
                if reason:
                    return reason
            elif self.desk.scene != 'rest':
                return '공부 중 · 보류'
        if offer:
            if offer.character_id != self.ui.character_id:
                return '캐릭터 변경'
            if offer.settings_version != self.snapshot['settings']['settings_version']:
                return '설정 변경'
            identity = _identity(offer.task)
            if identity is None or not any(_identity(t) == identity for t in self.snapshot['candidates']):
                return '일정 변경 또는 만료'
            if not _candidate_window(offer.task, self.now()):
                return '일정 만료 또는 시작 전'
            if not playing and identity[2] == 'followup' and any(
                    task.get('kind', 'reminder') == 'reminder'
                    for task in _candidates(self.snapshot, self.now())):
                return '예정 일정 알림 우선 · 지난 일정 확인 보류'
        return None

    async def cycle(self):
        await self.refresh()
        if self.clock()-self.heartbeat_at >= 20:
            await self.api.heartbeat(self.snapshot['settings']['settings_version'])
            self.heartbeat_at = self.clock()
        tasks, deliveries = await asyncio.gather(
            self.api.call('/future-tasks?limit=500'),self.api.call('/reminder-deliveries'))
        pending = []
        for task in tasks:
            try:
                end = task_window(task)[1]
                projected = {k: task.get(k) for k in ('task_id', 'title', 'due_date', 'due_time',
                             'scheduled_at', 'timezone', 'reminder_not_before', 'delete_after_delivery')}
                pending.append(dict(projected, status='pending', overdue=self.now() >= end))
            except (ValueError,TypeError,KeyError,AttributeError):
                continue
        self.tasks,self.deliveries = pending,deliveries[:10]
        self.decision = self.gate() or '알릴 일정 대기'
        if self.desk.active:
            self.decision = '대화 중 · 추가 알림 보류'
            return
        if self.gate():
            return
        candidates = _candidates(self.snapshot, self.now())
        if not candidates:
            return
        if self.desk.output != 'cosyvoice_tts':
            self.decision = '자동 알림은 기존 목소리 · CosyVoice 출력에서 사용해요'
            return
        cooldown_field = 'next_followup_start' if candidates[0].get('kind', 'reminder') == 'followup' else 'next_start'
        if self.clock() < getattr(self, cooldown_field):
            self.decision = '연결 재시도 대기'
            return
        offer = Offer(candidates[0],self.snapshot['settings']['settings_version'],self.clock(),[],self.ui.character_id)
        reason = self.gate(offer)
        if reason:
            self.decision = reason
            return
        if self.desk.start_session(offer) is False:
            self.decision = self.gate() or '자동 알림 시작 보류'
            return
        setattr(self, cooldown_field, self.clock()+60)
        self.decision = ('조건 충족 · 완료 확인 준비' if candidates[0].get('kind', 'reminder') == 'followup'
                         else '조건 충족 · 알림 준비')
        self.desk.record('알림','시간·PIR·휴식·Task 조건 충족 · 음성 연결')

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
