"""V1: 단일 프레임 고정 규칙 + 서버 날짜 기반 직접 알림."""
from dataclasses import replace
from datetime import datetime
import hashlib
import threading
from typing import Any

from .clock import SystemClock
from .companion import CompanionPolicy, LevelPolicy, Preferences
from .config import Settings
from .future_tasks import FutureTaskDetector, FutureTaskMemory
from .household import HouseholdContext, HouseholdObservation
from .laptop_voice import LaptopVoice, play_pcm
from .models import InterventionCandidate
from .predictor import RestEvidencePredictor
from .service import ProactiveService
from .vlm_config import VLMSettings


class TaskDirectPolicy(CompanionPolicy):
    def __init__(self, preferences: Preferences, memory: FutureTaskMemory, clock) -> None:
        # V1은 강도에 따라 관심사를 섞지 않고 같은 Task 전용 정책을 사용한다.
        super().__init__(preferences, clock,
            levels={name: LevelPolicy(300, 1, 86400, no_response_seconds=300) for name in ('low', 'medium', 'high')})
        self.memory = memory

    def eligible(self, candidate: InterventionCandidate) -> bool:
        return self.memory.fresh() and candidate.dedup_key in self.memory.active_keys and super().eligible(candidate)

    def context_candidates(self, facts: list[dict]) -> list[InterventionCandidate]:
        return []


class RuleBasedVoice(LaptopVoice):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.current_output_id: str | None = None
        self._output_lock = threading.Lock()

    def play_output(self, output_id: str, pcm: bytes) -> None:
        # 원격 I/O는 Agent lock 밖이다. 조회 중에는 센서 수집이 계속된다.
        if not self._output_lock.acquire(blocking=False):
            return
        try:
            self.runtime.agent.refresh_candidates(force=True)
            self.current_output_id = output_id
            super().play_output(output_id, pcm)
        finally:
            self.current_output_id = None
            self._output_lock.release()


class RuleBasedService(ProactiveService):
    def __init__(self, settings: VLMSettings, session: Any, *, memory=None, store=None,
                 clock=None, voice=None, emit=None, agent_settings=None, device_settings=None) -> None:
        clock = clock or SystemClock()
        if memory is None:
            if __package__.startswith('mindmate.'):
                from ..config import DEFAULT_USER_ID
                from ..db import remote_memory_helper
            else:
                from config import DEFAULT_USER_ID
                from db import remote_memory_helper
            memory = FutureTaskMemory(DEFAULT_USER_ID, remote_memory_helper, clock)
        if not isinstance(memory, FutureTaskMemory):
            raise TypeError('V1에는 FutureTaskMemory가 필요합니다.')
        identity = hashlib.sha256(memory.user_id.encode()).hexdigest()[:12]
        settings = replace(settings, scene_mode='household_rules', database=f'runtime/rule-v1-{identity}.sqlite3')
        policy = replace(agent_settings or Settings(), memory_refresh_seconds=30)
        super().__init__(settings, session, memory=memory, store=store, clock=clock, voice=voice,
                         emit=emit, agent_settings=policy, device_settings=device_settings)
        self.temporal = HouseholdContext(settings.observation_max_age_seconds)
        self.agent.predictor = RestEvidencePredictor(self.agent.settings, self.temporal, clock)
        self.agent.detector = FutureTaskDetector(clock)
        self.agent.companion = TaskDirectPolicy(Preferences(self.store, identity), memory, clock)
        self.agent.sensor_profile = dict(profile_version='household-rules-v1', model=settings.model_id,
                                        quantization=settings.quantization, raw_recording=False)
        if voice is None:
            self.voice = RuleBasedVoice(self.devices, self._emit_voice, play=self._play)
            self.voice.runtime = self.runtime
            # 기본 생성자는 connect하지 않는다. 새 voice의 콜백으로 바꾼다.
            self._output.send_event, self._output.is_ready = self.voice.send_event, self.voice.is_ready

    def parse_observation(self, raw: str, captured_at: datetime) -> HouseholdObservation:
        return self.temporal.parse(raw, captured_at)

    def block_reason(self) -> str | None:
        if not self.agent.companion.preferences.get()['proactive_enabled']:
            return 'proactive_off'
        if self.agent.last_memory_error or not self.agent.memory.fresh():
            return '서버 Task 조회 실패·진행 중 또는 최신 목록 없음'
        return super().block_reason()

    def _play(self, pcm: bytes, device: int | None, stop: threading.Event) -> bool:
        # prepare_playback 이후 reset_input과 dialogue_lock 대기 동안 바뀐 상태도 반영한다.
        with self.dialogue_lock:
            output_id = self.voice.current_output_id
            if output_id is None:
                return False
            agent = self.agent
            with agent._lock, self.store.transaction():
                record = agent.logger.get(output_id)
                candidate = agent.queue.get(record['candidate_id'])
                features = agent.extractor.extract(agent.context)
                allowed = (record['delivery_status'] in ('SENDING', 'ACCEPTED')
                           and record.get('playback_started_at') is not None and candidate is not None
                           and not self.block_reason()
                           and agent.queue.is_valid(candidate.candidate_id, self.clock.now())
                           and agent.companion.eligible(candidate)
                           and not agent.companion.hold_reason(agent, exclude=output_id)
                           and agent._notification_context_ok(features)
                           and agent.predictor.predict(features).value.value == 'YES')
                record.update(final_audio_allowed=bool(allowed), final_audio_check_at=self.clock.now().isoformat())
                agent.logger._update(record)
                if not allowed:
                    return False

            def started(timing: dict) -> None:
                # play_pcm은 실제 오디오 callback 밖에서 호출하므로 DB I/O가 가능하다.
                with self.store.transaction():
                    current = agent.logger.get(output_id)
                    current.update(actual_audio_started_at=timing['audio_started_at'], audio_start=timing)
                    agent.logger._update(current)

            self._speaking = True
            try:
                return play_pcm(pcm, device, stop, on_started=started)
            finally:
                self._speaking = False

    def handle_text(self, text: str) -> bool:
        commands = {'/proactive pause': False, '/proactive on': True}
        if text in commands:
            with self.dialogue_lock:
                self.agent.companion.preferences.update(proactive_enabled=commands[text])
            self.emit(self.status())
            return True
        return False
