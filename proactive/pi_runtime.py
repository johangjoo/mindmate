"""Pi scene opportunities using the established schedule/claim/playback flow."""
import asyncio
from dataclasses import dataclass
import os
import time

from proactive.client import CompanionClient
from proactive.policy import aware
from proactive.runtime import Offer, ProactiveRuntime
from pi_scene import PiSceneAnalysis


@dataclass
class PiOffer(Offer):
    # A consumed offer is an immutable decision record. Conversation entry may
    # reset live scene history without deleting this pre-play evidence.
    frequency: str
    decision_epoch: int


class _SceneUI:
    def __init__(self, runtime):
        self.runtime = runtime
        self.auto_request = False
        self.manual_request = False

    @property
    def state(self):
        return self.runtime.ui.state

    @property
    def studio(self):
        return getattr(self.runtime.ui, 'studio', False) is True

    def take_scene_request(self):
        self.manual_request = self.runtime.ui.take_scene_request()
        automatic, self.auto_request = self.auto_request, False
        return self.manual_request or automatic

    def update(self, **changes):
        settings = (self.runtime.snapshot or {}).get('settings', {})
        changes['scene_auto'] = self.runtime.speak and settings.get('enabled') is True
        judgement = changes.get('scene_judgement')
        if judgement and judgement.get('reason') == '조건 충족 · 자동 발화 꺼짐' and self.runtime.speak:
            changes['scene_judgement'] = dict(judgement, reason='사진 조건 충족')
        self.runtime.ui.update(**changes)


class _OpportunityScene(PiSceneAnalysis):
    def __init__(self, *args, **kwargs):
        self.capture = None
        super().__init__(*args, **kwargs)

    async def _infer(self, frames, generation):
        # Retain no image bytes after the base scene has finished its request.
        last = frames[-1]
        self.capture = dict(generation=generation, observed=last['captured_at'],
                            signature=list(last['signature']))
        await super()._infer(frames, generation)


class PiProactiveRuntime(ProactiveRuntime):
    """One camera and one scene request, with the existing delivery gates."""
    ANALYSIS_INTERVAL = 5.0

    def __init__(self, api, camera, ui, config, *, speak=True, clock=time.monotonic, scene_client=None,
                 robot=False):
        super().__init__(api, None, camera, ui, speak=speak, clock=clock)
        # Laptop windows also use the Pi UI protocol. Only the robot launcher
        # opts into the protected automatic opening here.
        self.robot = robot
        self.scene_ui = _SceneUI(self)
        self.scene = _OpportunityScene(config, self.scene_ui, clock=clock, client=scene_client)
        self._context = None
        self._round_context = None
        self._processed = 0
        self.ui.save_server_frequency = self._save_frequency
        self.ui.update(frequency_settings_version=None, intervention_state='idle')

    def _apply_frequency(self, settings):
        frequency = settings.get('proactive_frequency')
        if frequency is None:  # Existing servers have no account-wide control.
            return
        if frequency not in ('high', 'medium', 'low'):
            raise ValueError('Invalid server frequency')
        if self.ui.state.get('proactive_frequency') != frequency:
            store = getattr(self.ui, 'settings', None)
            if store is not None:
                store.save(dict(memory_enabled=self.ui.state['memory_enabled'],
                                proactive_frequency=frequency))
            self.offer = None
        self.ui.update(proactive_frequency=frequency,
                       frequency_settings_version=settings['settings_version'])

    async def refresh(self):
        await super().refresh()
        self._apply_frequency(self.snapshot['settings'])

    async def _save_frequency(self, frequency, version):
        if type(version) is not int or version != self.ui.state.get('frequency_settings_version'):
            raise ValueError('설정 새로고침 필요')
        # A local write and a polled snapshot must not apply in reverse order.
        async with self._refresh_lock:
            try:
                result = await self.api.call('/proactive-settings/frequency', 'PATCH', {
                    'proactive_frequency': frequency, 'settings_version': version,
                })
                self._apply_frequency(result)
                if self.snapshot is not None:
                    self.snapshot['settings'] = result
            except Exception as exc:
                self.offer = None
                self.snapshot = None
                self.ui.update(frequency_settings_version=None)
                raise ValueError('빈도 저장 결과 확인 필요') from exc
            self.fetched = -1e9  # Refresh all candidates and acknowledge the new version.

    @classmethod
    def from_env(cls, config, camera, ui):
        from config import read_bool_env
        if not read_bool_env('MINDMATE_PROACTIVE_ENABLED', False):
            return None
        if camera is None or not config.memory_api_key or not config.memory_user_id:
            raise ValueError('Pi proactive requires camera and account authentication')
        camera.share_frames = True
        api = CompanionClient(config.memory_server_url, config.memory_user_id, config.memory_api_key,
                              os.environ.get('MINDMATE_DEVICE_ID', 'mindmate-pi-prototype'))
        return cls(api, camera, ui, config, robot=True,
                   speak=read_bool_env('MINDMATE_PROACTIVE_SPEAK', False))

    def _host_gate(self, offer=None, *, playing=False):
        if getattr(self.camera, 'error', None):
            return '카메라 확인 필요'
        if isinstance(offer, PiOffer) and offer.frequency != self.ui.state.get('proactive_frequency', 'high'):
            return '판정 빈도 변경'
        return super().gate(offer, playing=playing)

    def _presence_hold(self):
        # V3.5 has no person-count field. A previous PIR pulse or image score
        # cannot substitute for a recent, usable camera observation.
        if self.scene.client.variant != 'v3_5':
            return None
        frame = self.camera.latest_frame()
        presence = frame.get('presence') if frame else None
        if not isinstance(presence, dict) or presence.get('ok') is not True:
            return '영상·인원 확인 대기'
        at, people = presence.get('at'), presence.get('people')
        now = self.clock()
        if type(at) not in (float, int) or not now - 2 <= at <= now:
            return '최신 인원 확인 대기'
        if type(people) is not int or people != 1:
            return '한 명 감지 대기'
        return None

    def gate(self, offer=None, *, playing=False):
        reason = self._host_gate(offer, playing=playing)
        if reason or playing:
            return reason
        # Recheck after wake/STOP handoff, including just before audio starts.
        return self._presence_hold()

    def _candidate_tasks(self):
        return super()._candidate_tasks()

    def _studio_task(self, task=None):
        # Mirror only the first pending candidate, never the account's full schedule.
        if self.scene_ui.studio:
            task = task or {}
            self.ui.update(studio_task=task.get('title') or '',
                           studio_due_date=task.get('due_date') or '',
                           studio_due_time=task.get('due_time') or '')

    async def _reset(self, reason):
        self.offer = None
        self._round_context = None
        self.scene_ui.auto_request = False
        await self.scene.cancel(reason)

    def _show_intervention(self, mode):
        # The session owns the indicator from handoff through the last audio
        # sample. The coordinator keeps ticking even while the robot speaks.
        current = self.ui.state.get('intervention_state')
        if mode != 'idle':
            if current in ('collecting', 'judging'):
                self.ui.update(intervention_state='idle')
            return
        if self.offer is not None:
            state = 'preparing'
        elif self.scene.collecting:
            state = 'collecting'
        elif self.scene.status == 'analyzing':
            state = 'judging'
        elif self.scene.status == 'error':
            state = 'error'
        elif self.scene.status == 'complete' and self.clock() < self.next_analysis:
            # A real result without an eligible offer. Stale results, empty
            # schedules and normal cancellations must not imply a decision.
            state = 'skipped'
        else:
            state = 'idle'
        self.ui.update(intervention_state=state)

    async def step(self):
        """A bounded coordinator tick; inference runs in PiSceneAnalysis's task."""
        self.observe()
        mode = self.ui.state.get('mode', 'idle')
        if getattr(self.camera, 'controllable', False):
            self.camera.set_hand_enabled(mode != 'idle' or bool(self.ui.state.get('gesture_test')))
        if self.clock() - self.fetched >= 30 or self.snapshot is None:
            try:
                await self.refresh()
                await self.api.heartbeat(self.snapshot['settings']['settings_version'])
            except Exception:
                # A fresh schedule alone is insufficient when this device's
                # registration/heartbeat was not acknowledged.
                self.snapshot = None
                self._studio_task()
                await self._reset('server_unavailable')
                self.ui.update(proactive='선제 알림 서버 연결 확인 필요', frequency_settings_version=None)
                raise

        # Snapshot/heartbeat can yield while the wake loop enters conversation.
        # Re-read both mode and scene after those awaits; stale idle state must
        # neither disable STOP nor start a new camera analysis during speech.
        self.observe()
        mode = self.ui.state.get('mode', 'idle')
        if getattr(self.camera, 'controllable', False):
            self.camera.set_hand_enabled(mode != 'idle' or bool(self.ui.state.get('gesture_test')))

        tasks = self._candidate_tasks()
        self._studio_task(tasks[0] if tasks else None)
        reason = self._host_gate()
        if reason is None and not tasks:
            reason = '알릴 일정 없음'
        if mode != 'idle':
            reason = '대화 중'
        elif tasks and self.cooling_down(tasks[0]):
            reason = '알림 간격 대기'
        version = self.snapshot['settings']['settings_version']
        # PIR motion -> clear is normal between pulses; base gate already keeps
        # presence for 600 s. Reset on eligibility/error changes, not each pulse.
        context = (version, tuple(self.identity(task) for task in tasks), self.ui.character_id,
                   mode, self.scene_epoch,
                   self.ui.state.get('proactive_frequency', 'high'), reason)
        if self._context is not None and context != self._context:
            await self._reset('context_changed')
        self._context = context

        # Keep the presence gate out of the shared context. Manual tests may
        # inspect an empty scene but must not create an automatic offer from it.
        if reason is None and self.speak:
            reason = self._presence_hold()
            if reason and self._round_context is not None:
                if self._round_context['manual']:
                    self._round_context['task'] = None
                else:
                    await self._reset('presence_lost')

        # Even a completed task must be consumed before requesting another one.
        if (reason is None and self.speak and self.offer is None and not self.scene.collecting
                and self.scene.work is None and self.clock() >= self.next_analysis):
            self.scene_ui.auto_request = True
        previous_round = self.scene.number
        await self.scene.tick(self.camera)
        if self.scene.number != previous_round:
            self._round_context = dict(number=self.scene.number, generation=self.scene.generation,
                manual=self.scene_ui.manual_request,
                task=dict(tasks[0]) if tasks and reason is None else None, settings_version=version,
                character_id=self.ui.character_id, epoch=self.scene_epoch,
                frequency=self.scene.policy.frequency, decision_epoch=self.scene.policy.epoch)
            self.offer = None

        if self.scene.policy.last_number > self._processed:
            self._processed = self.scene.policy.last_number
            self.next_analysis = self.clock() + self.ANALYSIS_INTERVAL
            proof, capture = self._round_context, self.scene.capture
            judgement = self.ui.state.get('scene_judgement', {})
            if (reason is None and proof and proof['number'] == self._processed and proof['task']
                    and capture and capture['generation'] == proof['generation'] == self.scene.generation
                    and proof['epoch'] == self.scene_epoch and judgement.get('action_ready') is True):
                offer = PiOffer(proof['task'], proof['settings_version'], capture['observed'],
                                capture['signature'], proof['character_id'], proof['frequency'],
                                proof['decision_epoch'])
                if self.gate(offer) is None:
                    self.offer = offer
            elif reason is None and self.scene.status == 'error':
                reason = self.scene.notice

        if reason:
            self.offer = None
        self._show_intervention(mode)
        if reason:
            self.ui.update(proactive=reason)
        elif self.offer is not None:
            self.ui.update(proactive='알림 준비' if self.speak else '사진 조건 충족 · 자동 발화 꺼짐')
        elif self.scene.collecting:
            self.ui.update(proactive='사진 수집 중')
        elif self.scene.busy:
            self.ui.update(proactive='상황 분석 중')
        else:
            self.ui.update(proactive=self.scene.notice if self.scene.status == 'error'
                           else self.ui.state.get('scene_judgement', {}).get('reason', '판정 대기'))

    async def run(self):
        self.camera.start()
        try:
            while True:
                try:
                    await self.step()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._studio_task()
                    await self._reset('runtime_error')
                    if self.ui.state.get('mode', 'idle') == 'idle':
                        self.ui.update(intervention_state='error')
                    self.ui.update(proactive='선제 알림 연결 확인 필요')
                    print('[pi-proactive]', type(exc).__name__)
                    await asyncio.sleep(5)
                await asyncio.sleep(.2)
        finally:
            self.offer = None
            self._studio_task()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self._studio_task()
        await self.scene.close()
        await asyncio.to_thread(self.camera.close)
