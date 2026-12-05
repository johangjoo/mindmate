"""명시적 main.py 옵션용 실시간 호스트. 모델 판단과 실제 전달 기록을 분리한다."""
from dataclasses import replace
from collections import deque
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import threading
import time
from uuid import uuid4
import base64

# V1 공용 모듈 재사용. mindmate 패키지 실행(main.py 패키지 모드)과 프로젝트 루트 실행을 모두 지원한다.
if __package__.startswith('mindmate.'):
    from ..proactive_v1.clock import SystemClock,utc
    from ..proactive_v1.config import Settings
    from ..proactive_v1.frame_quality import QualityGuard
    from ..proactive_v1.laptop import LaptopSettings
    from ..proactive_v1.laptop_voice import LaptopVoice,ResponseAudioBuffer,play_pcm
    from ..proactive_v1.memory import KST, RemoteMemoryAdapter
    from ..proactive_v1.future_tasks import FutureTaskMemory, FutureTaskDetector
    from ..proactive_v1.task_notifications import configure_task_notifications, handle_task_command, task_database, task_identity
    from ..proactive_v1.models import jsonable,DeliveryReceipt,DeliveryStatus
    from ..proactive_v1.output import CallbackOutputAdapter,RealtimeOutputAdapter
    from ..proactive_v1.runtime import ProactiveRuntime,local_path
    from ..proactive_v1.service import ProactiveService
    from ..proactive_v1.storage import SQLiteStore
    from ..proactive_v1.vlm_frames import LatestFrame
    from ..proactive_v1.vlm_process import VLMWorkerError
    from ..proactive_v1.companion import CompanionPolicy, Preferences
    from ..proactive_v1.companion_dialogue import CompanionDialogue
else:
    from proactive_v1.clock import SystemClock,utc
    from proactive_v1.config import Settings
    from proactive_v1.frame_quality import QualityGuard
    from proactive_v1.laptop import LaptopSettings
    from proactive_v1.laptop_voice import LaptopVoice,ResponseAudioBuffer,play_pcm
    from proactive_v1.memory import KST, RemoteMemoryAdapter
    from proactive_v1.future_tasks import FutureTaskMemory, FutureTaskDetector
    from proactive_v1.task_notifications import configure_task_notifications, handle_task_command, task_database, task_identity
    from proactive_v1.models import jsonable,DeliveryReceipt,DeliveryStatus
    from proactive_v1.output import CallbackOutputAdapter,RealtimeOutputAdapter
    from proactive_v1.runtime import ProactiveRuntime,local_path
    from proactive_v1.service import ProactiveService
    from proactive_v1.storage import SQLiteStore
    from proactive_v1.vlm_frames import LatestFrame
    from proactive_v1.vlm_process import VLMWorkerError
    from proactive_v1.companion import CompanionPolicy, Preferences
    from proactive_v1.companion_dialogue import CompanionDialogue
from .intent_protocol import SCORE_POLICIES
from .visual_intent_bridge import IntentBridgeSettings,VisualIntentBridge
from .visual_intent import parse_intent
from .visual_intent_process import B10FrameBuffer
from .remote_intent import create_intent_worker
from .presence import IDLE, PresenceGate, PresenceSettings, create_source
from .lifecycle import RetentionSettings, cleanup_database, cleanup_due, cleanup_run_folders
from .task_urgency import TimeUrgencyTaskPolicy

EVENT_LOG_MAX_BYTES = 10 * 1024 * 1024
# 생성된 음성을 버리지 않고 voice_recheck_timeout_seconds 동안 해제를 기다릴 수 있는 일시적 보류.
# VLM WAIT, DND, Task 무효, 재실 없음 등은 포함하지 않는다(즉시 재생 거부).
TRANSIENT_HOLDS = frozenset({'user_speaking', 'scene_changed_since_analysis', 'no_valid_model_observation',
                             '의도 관측 만료', '유효한 의도 관측 없음', '일반 대화 뒤 대기'})


def speech_latency(record: dict,audio_started_at: str) -> dict:
    """촬영(관측) → 발화 결정 → 재생 직전 검사 → 첫 출력 표본까지 단계별 지연(초).

    결정 → 재생 직전 구간에는 Realtime 음성 생성과 재확인 대기 시간이 포함된다.
    """
    def at(value):
        try:return utc(datetime.fromisoformat(value)) if value else None
        except (TypeError,ValueError):return None
    observed=at((record.get('situation') or {}).get('observation_at'))
    decided,checked,audio=at(record.get('timestamp')),at(record.get('pre_playback_at')),at(audio_started_at)
    span=lambda a,b:round((b-a).total_seconds(),3) if a and b else None
    return dict(capture_to_decision_s=span(observed,decided),decision_to_pre_playback_s=span(decided,checked),
                pre_playback_to_audio_s=span(checked,audio),capture_to_audio_s=span(observed,audio),
                observation_age_at_pre_playback_s=span(observed,checked))


class TestTaskOverlay:
    """명시적 테스트 옵션에만 사용. 원격 기억에 쓰지 않고 조회 결과에 별도 ID로 추가한다."""
    def __init__(self,memory,text: str,clock,emit) -> None:
        self.memory,self.text,self.clock,self.emit=memory,text,clock,emit
        self.created=utc(clock.now()).isoformat();self.id='visual-intent-test:'+uuid4().hex

    def retrieve(self) -> list[dict]:
        try:rows=self.memory.retrieve()
        except Exception as error:
            self.emit(dict(type='memory_error',error=type(error).__name__,test_task_still_available=True));rows=[]
        return [*rows,dict(memory_id=self.id,memory_type='task',content=self.text+' 미완료',
                          created_at=self.created,source='explicit_test_task')]


class TestFutureTaskMemory(FutureTaskMemory):
    """명시적 실험 전용: 운영 DB와 분리된 실행에서만 합성 Task를 추가한다."""
    def __init__(self, memory: FutureTaskMemory, text: str, emit) -> None:
        super().__init__(memory.user_id, memory.helper, memory.clock)
        self.emit = emit
        task_id = uuid4().int % (2**62) + 1
        self.test_source = f'future-task:{task_id}'
        self.test_row = dict(task_id=task_id, user_id=self.user_id, title=text,
            due_date=self.clock.now().astimezone(KST).date().isoformat(), due_time=None,
            scheduled_at=None, timezone='Asia/Seoul', time_precision='date',
            needs_clarification=True, status='pending', content='', memory_id=self.test_source)

    def retrieve(self) -> list[dict]:
        try:
            rows = super().retrieve()
        except Exception as error:
            self.emit(dict(type='memory_error', error=type(error).__name__, test_task_still_available=True))
            rows = []
            self._settings_snapshot = self.settings.get_all() if self.settings else {}
            self.fetched_at = utc(self.clock.now())
        if any(row.get('task_id') == self.test_row['task_id'] for row in rows):
            self.invalidate()
            raise ValueError('test task ID collision')
        test_row = dict(self.test_row, **self._settings_snapshot.get(self.test_row['task_id'], {}))
        self.rows = [*rows, test_row]
        self.active_keys = frozenset(c.dedup_key for c in FutureTaskDetector(self.clock).detect(self.rows))
        return self.rows


class LiveIntentVoice(LaptopVoice):
    def __init__(self,*args,on_general_speech,**kwargs) -> None:
        super().__init__(*args,**kwargs);self.on_general_speech=on_general_speech;self._general_turns=set()
        self._waiting_for_observation=False
        self._preparation_id=None;self._preparation_text=None;self._prepared_pcm=None
        self._preparation_attempted=False;self._preparation_started=0.;self._preparation_cancelled=False
        self._prepared_audio=ResponseAudioBuffer(round(self.settings.max_output_seconds*24000*2))

    def prepare_question(self,text: str) -> bool:
        """독립 Realtime 응답을 RAM에만 준비한다. Agent 허락/출력 상태는 만들지 않는다."""
        if self._preparation_attempted or not self.is_ready():return False
        self._preparation_attempted=True;self._preparation_id='prepare-'+uuid4().hex
        self._preparation_text=text;self._preparation_started=time.monotonic()
        try:
            self.send_event(dict(type='response.create',event_id=self._preparation_id,response=dict(
                conversation='none',input=[],output_modalities=['audio'],tools=[],tool_choice='none',
                metadata=dict(visual_intent_preparation=self._preparation_id),
                instructions='다음 문장만 한국어로 읽으세요. 설명이나 답변을 덧붙이지 마세요: '+text)))
        except Exception:
            self._preparation_id=None
            self.emit(dict(type='permission_audio_prepare_failed'))
            return False
        self.emit(dict(type='permission_audio_prepare_started'))
        return True

    def preparation_pending(self) -> bool:
        return self._preparation_id is not None

    def poll_preparation(self) -> None:
        """네트워크 작업은 발화 gate 잠금 밖에서 한다. 무응답은 명시적인 장치 오류다."""
        if (self._preparation_id and not self._preparation_cancelled
                and time.monotonic()-self._preparation_started>10 and self._prepared_audio.response_id):
            self._preparation_cancelled=True
            self.send_event(dict(type='response.cancel',response_id=self._prepared_audio.response_id))
        if self._preparation_id and time.monotonic()-self._preparation_started>15:
            self.last_error='permission_audio_prepare_timeout'
            self.emit(dict(type='voice_error',error=self.last_error))
            self.close()

    def submit_prepared(self,message) -> bool:
        if message.kind.value!='PERMISSION' or message.content!=self._preparation_text:return False
        with self._state_lock:
            if (not self._prepared_pcm or not self._connection_ready() or self._playing
                    or self._requested_output is not None or not self._play_queue.empty()):return False
            self._play_queue.put_nowait((message.output_id,self._prepared_pcm))
        self.emit(dict(type='prepared_question_submitted',output_id=message.output_id))
        return True

    def _handle_preparation(self,event: dict) -> bool:
        """사전 생성 이벤트는 Runtime의 실제 output_id/응답 판정으로 보내지 않는다."""
        kind=event.get('type');response=event.get('response') or {}
        if kind=='response.created' and self._preparation_id and (response.get('metadata') or {}).get('visual_intent_preparation')==self._preparation_id:
            self._prepared_audio.start(response['id'],self._preparation_id)
            return True
        rid=self._prepared_audio.response_id
        if not rid:return False
        if kind=='response.output_audio.delta' and event.get('response_id')==rid:
            try:data=base64.b64decode(event.get('delta',''),validate=True)
            except (ValueError,TypeError):data=b'x'
            self._prepared_audio.append(rid,data)
            return True
        if kind=='response.done' and response.get('id')==rid:
            result=self._prepared_audio.finish(rid,response.get('status')=='completed' and not self._preparation_cancelled)
            with self._state_lock:
                self._prepared_pcm=result[1]
                if self._requested_output==self._preparation_id:self._requested_output=None
                self._preparation_id=None
            self.emit(dict(type='permission_audio_prepared',available=bool(self._prepared_pcm),
                latency_s=time.monotonic()-self._preparation_started,bytes=len(self._prepared_pcm or b'')))
            return True
        return event.get('response_id')==rid

    def is_ready(self) -> bool:
        return not self._waiting_for_observation and super().is_ready()

    def handle_event(self,event: dict) -> None:
        if self._handle_preparation(event):return
        dialogue=self.runtime.agent.dialogue if self.runtime else None
        if dialogue:dialogue.event(event)
        if event.get('type') in ('input_audio_buffer.speech_started','input_audio_buffer.speech_stopped',
                'conversation.item.input_audio_transcription.completed','conversation.item.input_audio_transcription.failed'):
            # 답변 기한 밖의 발화도 구분한다. 진단에는 원본 음성이나 전사 내용을 복사하지 않는다.
            active=self.runtime.agent.permission.active() if self.runtime else None
            self.emit(dict(type='voice_input_event',event_kind=event['type'],item_id=event.get('item_id'),
                permission_state=active['state'] if active else None,
                probe_id=active['probe_id'] if active else None,audio_ready=self.audio_ready()))
        if event.get('type')=='input_audio_buffer.speech_started' and self.audio_ready():
            active=self.runtime.agent.permission.active() if self.runtime else None
            if not active or active['state']!='AWAITING_RESPONSE':
                self._general_turns.add(event.get('item_id'));self.on_general_speech('vad')
        stopped=event.get('type')=='input_audio_buffer.speech_stopped' and event.get('item_id') in self._general_turns
        if stopped:self._general_turns.discard(event.get('item_id'))
        super().handle_event(event)
        # 발화 종료 뒤 짧은 보류를 시작하고 판단 thread를 깨운다. speech 상태가 갱신된 뒤 호출한다.
        if stopped:self.on_general_speech('vad')
        if dialogue:dialogue.poll()

    def close(self) -> None:
        with self._state_lock:
            if self._preparation_id and self._requested_output==self._preparation_id:self._requested_output=None
            self._prepared_pcm=None;self._preparation_id=None
        super().close()

    def play_output(self,output_id: str,pcm: bytes) -> None:
        if isinstance(self.runtime.agent.memory, FutureTaskMemory):
            self.runtime.agent.refresh_candidates(force=True)
        # 새 휴식 결과가 도착해도 이전 장면에서 만든 질문을 되살리지 않는다.
        record=self.runtime.agent.logger.get(output_id)
        service=getattr(self,'live_service',None)
        if service:service.speech_stats['audio_generated']+=1
        if service and record['output_kind']=='PERMISSION' and (record.get('situation') or {}).get('scene_epoch')!=service._epoch:
            self.reject_unplayed(output_id)
            self.emit(dict(type='playback_rejected',output_id=output_id,reason='output_scene_epoch_changed'))
            service.note_playback_outcome(output_id,self.runtime.agent.logger.get(output_id),'output_scene_epoch_changed')
            return
        reason=service.block_reason() if service and record['output_kind'] in ('NOTIFICATION','DIRECT') else None
        if reason in TRANSIENT_HOLDS:
            # 이미 생성한 음성을 사소한 지연으로 버리지 않는다. 발화 종료/새 관측을 제한 시간만 기다리고,
            # 판단 자체는 재생 직전 gate(prepare_playback/_play)가 최신 상태로 다시 한다. 음성 worker만 대기한다.
            deadline=time.monotonic()+service.intent_settings.voice_recheck_timeout_seconds
            self._waiting_for_observation=True;started=time.monotonic()
            self.emit(dict(type='notification_recheck_wait',output_id=output_id,output_kind=record['output_kind'],hold_reason=reason))
            try:
                while (not self.stop.is_set() and not service.stop.is_set() and time.monotonic()<deadline
                       and service.block_reason() in TRANSIENT_HOLDS):
                    service.stop.wait(.05)
            finally:self._waiting_for_observation=False
            self.emit(dict(type='notification_recheck_done',output_id=output_id,waited_s=round(time.monotonic()-started,3),
                           hold_reason=service.block_reason()))
        self._playing_output_id=output_id
        super().play_output(output_id,pcm)
        record=self.runtime.agent.logger.get(output_id)
        if service:service.note_playback_outcome(output_id,record)
        if self.runtime.agent.dialogue:self.runtime.agent.dialogue.delivered(output_id)
        self.emit(dict(type='playback_result',output_id=output_id,
                       delivery_status=record.get('delivery_status'),
                       playback_started_at=record.get('playback_started_at')))


class VisualIntentLiveService(ProactiveService):
    """기존 서비스의 장치 수명/출력 잠금/종료를 재사용하며 휴식 투표는 사용하지 않는다."""
    def __init__(self,settings,session,*,intent_settings: IntentBridgeSettings | None = None,
                 memory=None,store=None,clock=None,voice=None,emit=None,agent_settings=None,
                 device_settings=None,test_task: str | None = None,run_directory: Path | None = None,
                 permission_mode: bool = False,presence_settings: PresenceSettings | None = None,
                 retention: RetentionSettings | None = None,presence_source=None) -> None:
        self.settings,self.session=settings,session
        intent_settings=intent_settings or IntentBridgeSettings(enabled=settings.enabled)
        if permission_mode:intent_settings=replace(intent_settings,decision_policy='rest_only')
        if intent_settings.decision_policy in SCORE_POLICIES:
            intent_settings = replace(intent_settings, inference_requires_task=True)
        self.intent_settings=intent_settings
        self.clock=clock or SystemClock();self.devices=device_settings or replace(LaptopSettings(),semantic_models=False)
        self.stop=threading.Event();self.dialogue_lock=threading.RLock();self._scene_lock=threading.RLock()
        self._resource_lock=threading.Lock()
        self._decision_wakeup=threading.Event()
        self._event_lock=threading.Lock();self._threads=[];self._started=False;self._closed=False
        self._user_at=None;self._speaking=False;self._last_published=None
        self.last_frame_at=None;self.frame_error='camera_starting';self.model_state='starting'
        self.last_error=None;self.last_inference=None;self.last_decision=None;self.next_analysis_at=None
        self._score_error: str | None = None
        self._anchor=None;self._latest_signature=None;self._changed=False;self._epoch=0
        self._awaiting_scene_confirmation=False
        self._scene_rechecks=0;self._recheck_pending=False;self._last_started_monotonic=None
        self._last_analysis=None;self._scenario='unassigned';self._analysis_ids=set()
        self._sensor_diagnostic=None
        # 현재 재실/활성 상태는 메모리에만 둔다. 재시작 시 IDLE에서 시작한다(presence 비활성은 항상 활성).
        self.presence=PresenceGate(presence_settings or PresenceSettings())
        self._presence_source=presence_source;self._presence_state=self.presence.state()
        self.retention=retention or RetentionSettings()
        self._invalid_results=0;self._inference_succeeded=False
        self._work_available = intent_settings.decision_policy not in SCORE_POLICIES
        self.inference_requests=0
        # 생성된 음성 중 실제 재생을 시작하지 못한 빈도. 메모리에만 두며 재시작 시 초기화된다.
        self.speech_stats=dict(audio_generated=0,playback_started=0,not_played=0,yielded=0,not_played_reasons={})
        self._recent_analysis_ids=deque()
        self._test_frames_saved=False
        self._analysis_by_observation={};self._epochs_by_observation={}
        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid4().hex[:8]
        self.run_directory=Path(run_directory) if run_directory else local_path('runtime/visual-intent-live/'+stamp+'/events.jsonl').parent
        if not self.run_directory.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError('run directory must be inside project')
        self.run_directory.mkdir(parents=True,exist_ok=True)
        self._console=emit or (lambda event:print('[VisualIntent] '+json.dumps(event,ensure_ascii=False),flush=True))
        self.emit=self._emit
        self.task_mode='real_plus_explicit_test' if test_task else 'real_memory'
        if memory is None:
            if __package__.startswith('mindmate.'):
                from ..config import DEFAULT_USER_ID
                from ..db import remote_memory_helper
            else:
                from config import DEFAULT_USER_ID
                from db import remote_memory_helper
            memory=(RemoteMemoryAdapter.from_mindmate(DEFAULT_USER_ID) if permission_mode else
                    FutureTaskMemory(DEFAULT_USER_ID, remote_memory_helper, self.clock))
            identity=hashlib.sha256(DEFAULT_USER_ID.encode()).hexdigest()[:12]
        else:identity='injected_adapter'
        task_memory = isinstance(memory, FutureTaskMemory)
        if task_memory:
            identity = task_identity(memory.user_id)
            self.task_mode = 'real_tasks_plus_explicit_test' if test_task else 'future_tasks'
        if test_task:
            memory=(TestFutureTaskMemory(memory,test_task,self.emit) if task_memory else
                    TestTaskOverlay(memory,test_task,self.clock,self.emit))
        database=(self.run_directory/'agent.sqlite3' if test_task else
                  local_path(task_database(memory.user_id)) if task_memory else
                  local_path('runtime/visual-intent-live/agent-'+identity+'.sqlite3'))
        self.store=store or SQLiteStore(database)
        self.worker=self._create_worker()
        self.frames=LatestFrame(settings,QualityGuard())
        self.buffer=B10FrameBuffer(intent_settings.observation_window_seconds,sampling=intent_settings.frame_sampling)
        self._owns_voice=voice is None
        self.voice=voice or self._new_voice()
        self._output=RealtimeOutputAdapter(self.voice.send_event,self.voice.is_ready)
        policy=replace(agent_settings or Settings(),require_sound_features=True,require_motion_features=False,
                       sound_block_rms=self.devices.sound_block_rms)
        if task_memory:policy=replace(policy,memory_refresh_seconds=30)
        self.bridge=VisualIntentBridge(intent_settings,session=session,memory=memory,
            output=CallbackOutputAdapter(self._deliver),store=self.store,clock=self.clock,agent_settings=policy)
        self.bridge.model_ready=False
        self.agent=self.bridge.agent;self.agent.intervention_gate=self.block_reason
        self.agent.situation_provider=self.situation
        self.agent.dedup_wait_records=True  # 상시 실행: 같은 보류 상태를 매 tick DB에 쓰지 않는다.
        self._preferences_store=None
        if task_memory:
            configure_task_notifications(self.agent)
            self.agent.companion=TimeUrgencyTaskPolicy(self.agent.companion.preferences,memory,self.clock)
        elif not permission_mode:
            # 테스트 주입은 테스트 DB를 사용하고 실제 실행은 사용자별 영속 설정을 공유한다.
            self._preferences_store=store or SQLiteStore(local_path('runtime/companion-settings.sqlite3'))
            self.agent.companion=CompanionPolicy(Preferences(self._preferences_store,identity),self.clock)
        self.runtime=ProactiveRuntime(self.agent);self.voice.runtime=self.runtime
        if isinstance(self.voice,LiveIntentVoice):
            self.voice.live_service=self
            if self.agent.companion:
                self.agent.dialogue=CompanionDialogue(self.voice)
        self.emit(dict(type='live_created',enabled=settings.enabled,task_mode=self.task_mode,run_directory=str(self.run_directory),
                       participant_evaluation=None,decision_policy=intent_settings.decision_policy,
                       scene_change_threshold=intent_settings.effective_scene_change_threshold,
                       observation_window_seconds=intent_settings.observation_window_seconds,
                       analysis_interval_seconds=settings.inference_interval_seconds))

    def _emit(self,event: dict) -> None:
        row=dict(event,recorded_at=utc(self.clock.now()).isoformat(),scenario=self._scenario,task_mode=self.task_mode)
        with self._event_lock:
            path=self.run_directory/'events.jsonl'
            if path.exists() and path.stat().st_size>=EVENT_LOG_MAX_BYTES:
                older=self.run_directory/'events.jsonl.1'
                if older.exists():older.replace(self.run_directory/'events.jsonl.2')
                path.replace(older)
            with path.open('a',encoding='utf-8') as handle:
                handle.write(json.dumps(jsonable(row),ensure_ascii=False,allow_nan=False)+'\n')
        self._console(jsonable(row))

    @staticmethod
    def _signature(frame):
        import cv2
        return cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(64,48)).astype(float)/255

    def publish_frame(self,frame,captured_at: datetime) -> None:
        if self.stop.is_set():return
        transition=None
        with self._scene_lock:
            if self.last_frame_at and captured_at<=self.last_frame_at:return
            if frame is not None and self._last_published and (captured_at-self._last_published).total_seconds()<.2:return
            self._last_published=captured_at;self.last_frame_at=captured_at
            accepted=self.frames.publish(frame,captured_at);self.frame_error=self.frames.error
            self.buffer.publish(frame,captured_at,valid=accepted)
            changed=not accepted;difference=None
            if accepted:
                self._latest_signature=self._signature(frame)
            if accepted and self._anchor is not None:
                import numpy as np
                difference=float(np.mean(np.abs(self._latest_signature-self._anchor)))
                changed=difference>self.intent_settings.effective_scene_change_threshold
            if changed and not self._changed:
                self._epoch+=1;self._changed=True
                transition=dict(type='scene_invalidated',epoch=self._epoch,captured_at=captured_at.isoformat(),
                    mean_difference=difference,frame_error=self.frame_error,analysis_id=self._last_analysis)
            if changed:
                self._awaiting_scene_confirmation=True
                self._recheck_pending=self._scene_rechecks<self.intent_settings.max_scene_rechecks
        if changed:self.bridge.invalidate('scene_changed_or_invalid')
        if transition:self.emit(transition)

    def begin_analysis(self,frames: list[dict]) -> dict:
        with self._scene_lock:
            self._anchor=self._signature(frames[-1]['image']);self._changed=False
            # 선택 이후 들어온 최신 프레임을 잊으면 이미 지난 장면을 허가할 수 있다.
            if self._latest_signature is not None:
                import numpy as np
                if float(np.mean(np.abs(self._latest_signature-self._anchor)))>self.intent_settings.effective_scene_change_threshold:
                    self._epoch+=1;self._changed=True
                    self._awaiting_scene_confirmation=True
            started=time.monotonic()
            ticket=dict(analysis_id=uuid4().hex,epoch=self._epoch,
                captured_at=frames[-1]['timestamp'],frame_times=[f['timestamp'] for f in frames],
                frame_times_iso=[datetime.fromtimestamp(f['timestamp'],timezone.utc).isoformat() for f in frames],
                started_at=utc(self.clock.now()).isoformat(),started_monotonic=time.perf_counter(),
                start_interval_s=None if self._last_started_monotonic is None else started-self._last_started_monotonic)
            self._last_started_monotonic=started
            self._analysis_ids.add(ticket['analysis_id'])
            self._recent_analysis_ids.append(ticket['analysis_id'])
            if len(self._recent_analysis_ids)>512:self._analysis_ids.discard(self._recent_analysis_ids.popleft())
        self.emit(dict(type='analysis_start',**{k:v for k,v in ticket.items() if k!='started_monotonic'}))
        if (self.intent_settings.save_test_frames and not self._test_frames_saved
                and self.task_mode in ('real_plus_explicit_test', 'real_tasks_plus_explicit_test')):
            # 명시적 테스트에서 첫 입력 세 장만 보존한다. 일반 운영은 원본 영상을 저장하지 않는다.
            import cv2
            folder=self.run_directory/'test_input';folder.mkdir(exist_ok=True)
            for i,frame in enumerate(frames):
                if not cv2.imwrite(str(folder/f'{i}.png'),frame['image']):raise OSError('test_frame_write_failed')
            self._test_frames_saved=True
            self.emit(dict(type='test_frames_saved',analysis_id=ticket['analysis_id'],directory=str(folder),frame_times=ticket['frame_times']))
        return ticket

    def accept_result(self,ticket: dict,result: dict) -> bool:
        self.last_inference=result;self._last_analysis=ticket['analysis_id']
        parsed = parse_intent(result.get('raw', ''), decision_policy=self.intent_settings.decision_policy)
        valid=not result.get('error') and not result.get('hit_token_limit')
        if self.intent_settings.decision_policy in SCORE_POLICIES:
            self._score_error = parsed.error if parsed.error in (
                'invalid_output: missing_score', 'invalid_output: invalid_score') else None
            valid = valid and parsed.error is None
        with self._scene_lock:
            same=ticket['epoch']==self._epoch and not self._changed and not self.stop.is_set()
            at=datetime.fromtimestamp(ticket['captured_at'],timezone.utc)
            if valid:
                key=(at.isoformat(),result['raw'])
                self._analysis_by_observation.setdefault(key,ticket['analysis_id'])
                self._epochs_by_observation.setdefault(key,ticket['epoch'])
        if valid:
            applied=self.bridge.accept(result['raw'],datetime.fromtimestamp(ticket['captured_at'],timezone.utc),
                dict(analysis_id=ticket['analysis_id'],frame_times=ticket['frame_times'],scene_unchanged=same,
                     latency_s=result.get('latency_s'),output_tokens=result.get('output_tokens')))
        else:
            self.bridge.invalidate('invalid_model_result');applied=False
        self.bridge.model_ready=valid and self.model_state=='ready'
        # DB 기록 중 카메라가 바뀌었을 수 있다. 수락 직전 값으로 성공을 보고하지 않는다.
        with self._scene_lock:
            same=same and ticket['epoch']==self._epoch and not self._changed and not self.stop.is_set()
        if valid and not same:
            self._scene_rechecks+=1
            exhausted=self._scene_rechecks>=self.intent_settings.max_scene_rechecks
            # 불안정 장면을 무한한 특수 재시도로 취급하지 않는다. 정상 최신 관측은 계속한다.
            self._recheck_pending=not exhausted
            if self._scene_rechecks<=self.intent_settings.max_scene_rechecks:
                self.emit(dict(type='scene_recheck_exhausted' if exhausted else 'scene_recheck_requested',
                    analysis_id=ticket['analysis_id'],attempt=self._scene_rechecks,old_ask_cancelled=True))
        elif applied and same:
            self._scene_rechecks=0;self._recheck_pending=False
            with self._scene_lock:
                # accept 중 새 프레임이 들어온 경우에도 확인 플래그를 잘못 해제하지 않는다.
                if ticket['epoch']==self._epoch and not self._changed:
                    recovered=self._awaiting_scene_confirmation
                    self._awaiting_scene_confirmation=False
                else:recovered=False;same=False
            if recovered:self.emit(dict(type='scene_confirmed',analysis_id=ticket['analysis_id'],epoch=ticket['epoch']))
        completed=utc(self.clock.now())
        self.emit(dict(type='analysis_complete',analysis_id=ticket['analysis_id'],frame_times=ticket['frame_times'],
            frame_times_iso=ticket['frame_times_iso'],
            completed_at=completed.isoformat(),raw=result.get('raw'),prediction=parsed.prediction(),
            observation_to_decision_s=(completed-at).total_seconds(),phase_s=result.get('phase_s'),
            gpu_memory_mb={key:result.get(key) for key in ('allocated_before_mb','reserved_before_mb','peak_allocated_mb','peak_reserved_mb')},
            model_error=result.get('error') or parsed.error,issues=parsed.issues,model_latency_s=result.get('latency_s'),
            host_latency_s=time.perf_counter()-ticket['started_monotonic'],output_tokens=result.get('output_tokens'),
            analysis_epoch=ticket['epoch'],current_epoch=self._epoch,awaiting_confirmation=self._awaiting_scene_confirmation,
            usable=applied and same and not parsed.error,hold_reason=self.block_reason(),voice_delivered=False))
        # 24시간 실행에서도 분석 ID/원문 사본이 무제한 쌓이지 않게 한다. 원본은 JSONL/DB에 있다.
        with self._scene_lock:
            while len(self._analysis_by_observation)>128:
                key=next(iter(self._analysis_by_observation))
                self._analysis_by_observation.pop(key);self._epochs_by_observation.pop(key,None)
        usable=bool(applied and same and not parsed.error)
        if usable:self._decision_wakeup.set()
        return usable

    def block_reason(self) -> str | None:
        if not self.presence.active():return 'presence_idle'
        if isinstance(self.agent.memory, FutureTaskMemory):
            if self.agent.last_memory_error or not self.agent.memory.fresh():
                return 'task_snapshot_unavailable_or_stale'
        if self.stop.is_set() or self.model_state!='ready':return 'model_not_ready_or_stopped'
        if not self.bridge.model_ready:return self._score_error or 'model_result_invalid_or_unavailable'
        # 서버 VAD가 지금 음성을 듣는 중이면 보류한다. TV/다른 사람 음성과 구분하지 못한다.
        if self.user_speaking():return 'user_speaking'
        observation=self.bridge.situation()
        with self._scene_lock:
            if self.frame_error or self.last_frame_at is None or not 0<=(utc(self.clock.now())-utc(self.last_frame_at)).total_seconds()<=2:
                return 'camera_invalid_or_stale'
            if self._changed or self._awaiting_scene_confirmation:return 'scene_changed_since_analysis'
            if observation['observation_at'] is None:return 'no_valid_model_observation'
            epoch=self._epochs_by_observation.get((observation['observation_at'],observation['raw']))
            if epoch!=self._epoch:return 'scene_changed_since_analysis'
        reason=self.bridge.block_reason()
        if reason:return reason
        if isinstance(self.voice,LiveIntentVoice) and self.voice.preparation_pending():return 'question_audio_preparing'
        return None

    def user_speaking(self) -> bool:
        """Realtime 서버 VAD의 현재 발화 상태. 주입된 Mock/호스트 Adapter는 명시적 True만 인정한다."""
        try:return self.voice.speech_active() is True
        except Exception:return False

    def dialogue_block_reason(self) -> str | None:
        """사용자가 요청한 후속 답변은 VLM 휴식 동의를 다시 요구하지 않는다."""
        if (self.stop.is_set() or self.session.is_responding or not self.session.is_connected
                or not self.session.is_session_configured or getattr(self.session,'agent_mode_switch_requested',False)):return 'conversation_unavailable'
        if self.agent.companion and not self.agent.companion.preferences.get()['proactive_enabled']:return 'proactive_off'
        if self.voice.speech_active():return 'user_speaking'
        if not self.presence.active():return 'presence_idle'
        # ContextManager는 Agent lock 안의 단일 작성자 계약이다. 재생 thread도 같은 lock으로 읽는다.
        with self.agent._lock:features=self.agent.extractor.extract(self.agent.context)
        if (features.person_count!=1 or features.speech_active_now is not False
                or features.camera_data_age_sec is None or features.audio_data_age_sec is None
                or not 0<=features.camera_data_age_sec<=self.agent.settings.sensor_max_age_seconds
                or not 0<=features.audio_data_age_sec<=self.agent.settings.sensor_max_age_seconds):return 'presence_or_audio_unavailable'
        if self.bridge.dnd_active():return 'DND'
        return None

    def situation(self) -> dict:
        observation=self.bridge.situation()
        with self._scene_lock:
            analysis_id=self._analysis_by_observation.get((observation['observation_at'],observation['raw']))
            epoch=self._epochs_by_observation.get((observation['observation_at'],observation['raw']))
        return dict(observation,model_state=self.model_state,last_error=self.last_error,
                    analysis_id=analysis_id,scene_epoch=epoch,latest_completed_analysis_id=self._last_analysis,task_mode=self.task_mode)

    def status(self) -> dict:
        return dict(type='visual_intent_status',**self.situation(),decision=jsonable(self.last_decision),
            companion_settings=self.agent.companion.preferences.get() if self.agent.companion else None,
            hold_reason=self.block_reason(),agent_reason=getattr(self.last_decision,'reason',None),
            memory_error=self.agent.last_memory_error,latency_s=(self.last_inference or {}).get('latency_s'),
            frame_error=self.frame_error,sensors=self._sensor_diagnostic,
            current_epoch=self._epoch,awaiting_scene_confirmation=self._awaiting_scene_confirmation,
            frame_sampling=self.intent_settings.frame_sampling,frame_buffer=self.buffer.diagnostic(self.clock.now()),
            presence=self.presence.snapshot(),inference_work_available=self._work_available,
            inference_requests=self.inference_requests,speech_stats=self.speech_stats)

    def note_playback_outcome(self,output_id: str,record: dict,reason: str | None = None) -> None:
        """생성 음성이 재생되지 못한 경우 사유를 집계한다. 원문 음성/전사는 기록하지 않는다."""
        if record.get('actual_audio_started_at') or record.get('delivery_status')=='DELIVERED':return
        reason=reason or record.get('direct_hold_reason') or self.block_reason() or (
            'pre_playback_check_failed' if record.get('pre_playback_allowed') is False else 'playback_not_started')
        stats=self.speech_stats;stats['not_played']+=1
        stats['not_played_reasons'][reason]=stats['not_played_reasons'].get(reason,0)+1
        self.emit(dict(type='generated_audio_not_played',output_id=output_id,output_kind=record.get('output_kind'),
                       reason=reason,analysis_id=self._output_analysis(output_id),
                       audio_generated=stats['audio_generated'],not_played=stats['not_played']))

    def _deliver(self,message):
        with self.dialogue_lock:
            reason=self.block_reason()
            if reason:receipt=DeliveryReceipt(DeliveryStatus.FAILED,reason)
            elif isinstance(self.voice,LiveIntentVoice) and self.voice.submit_prepared(message):
                receipt=DeliveryReceipt(DeliveryStatus.ACCEPTED,'준비된 질문 접수. 실제 재생 ACK 대기')
            else:receipt=self._output.deliver(message)
        candidate=self.agent.queue.get(message.candidate_id)
        source=('explicit_test_task' if candidate.source_memory_id.startswith('visual-intent-test:') or
                candidate.source_memory_id==getattr(self.agent.memory,'test_source',None) else self.task_mode)
        self.emit(dict(type='voice_submission',output_id=message.output_id,output_kind=message.kind.value,
            probe_id=message.probe_id,
            task_source=source,delivery_status=receipt.status.value,hold_reason=self.block_reason(),
            analysis_id=self._output_analysis(message.output_id),latest_analysis_id=self._last_analysis,actual_playback_completed=False))
        return receipt

    def _play(self,pcm: bytes,device: int | None,stop: threading.Event) -> bool:
        """허가 시각과 실제 출력 장치의 첫 표본 시각을 분리한다."""
        with self.dialogue_lock:
            output_id=getattr(self.voice,'_playing_output_id',None)
            record=self.agent.logger.get(output_id) if output_id else {}
            if record.get('output_kind')=='DIALOGUE':
                if self.dialogue_block_reason() or not self.agent.dialogue or not self.agent.dialogue.valid(record):return False
            elif self.block_reason():return False
            if record.get('output_kind')=='DIRECT':
                companion=self.agent.companion
                candidate=self.agent.queue.get(record['candidate_id'])
                if not companion or not candidate or not companion.eligible(candidate) or companion.hold_reason(self.agent,exclude=output_id):return False
                if not self.agent.queue.is_valid(candidate.candidate_id,self.clock.now()):return False
                with self.agent._lock:features=self.agent.extractor.extract(self.agent.context)
                if self.agent.predictor.predict(features).value.value!='YES':return False
            if record.get('output_kind')=='PERMISSION' and (record.get('situation') or {}).get('scene_epoch')!=self._epoch:return False
            self._speaking=True
            def started(timing):
                with self.store.transaction():
                    current=self.agent.logger.get(output_id)
                    current.update(actual_audio_started_at=timing['audio_started_at'],audio_timing_source=timing['timing_source'])
                    self.agent.logger._update(current)
                self.speech_stats['playback_started']+=1
                self._emit_voice(dict(type='audio_playback_started',output_id=output_id,
                    output_kind=record['output_kind'],**timing))
                self.emit(dict(type='speech_latency',output_id=output_id,output_kind=record['output_kind'],
                    **speech_latency(current,timing['audio_started_at']),
                    observation_max_age_seconds=self.intent_settings.observation_max_age_seconds))
            # 재생 중 일반 대화가 시작되면 출력을 멈추고 제어권을 넘긴다. 재생 중에는 마이크를 서버로 보내지 않으므로
            # (자기 음성 재인식 방지) 서버 VAD로 사용자의 끼어들기를 감지할 수는 없다.
            halt=threading.Event();done=threading.Event();yielded=[]
            def watch():
                while not done.wait(.05):
                    reason='voice_stopped' if stop.is_set() else self.playback_yield_reason()
                    if reason:
                        if reason!='voice_stopped':yielded.append(reason)
                        halt.set();return
            watcher=threading.Thread(target=watch,daemon=True,name='ProactivePlaybackYield');watcher.start()
            try:
                delivered=play_pcm(pcm,device,halt,on_started=started)
                done.set();watcher.join(1)
                if yielded:
                    self.speech_stats['yielded']+=1
                    self.emit(dict(type='playback_yielded',output_id=output_id,output_kind=record['output_kind'],reason=yielded[0]))
                self._emit_voice(dict(type='audio_playback_finished',output_id=output_id,
                    output_kind=record['output_kind'],drained=delivered))
                return delivered and not yielded
            finally:
                done.set();self._speaking=False

    def playback_yield_reason(self) -> str | None:
        """재생 중 감시: 본 앱 대화 응답/모드 전환/연결 해제/종료 요청이면 재생을 멈춘다."""
        if self.stop.is_set():return 'service_stopped'
        if (self.session.is_responding or getattr(self.session,'agent_mode_switch_requested',False)
                or not self.session.is_connected):return 'conversation_started'
        return None

    def _output_analysis(self,output_id: str | None) -> str | None:
        if not output_id:return None
        try:return (self.agent.logger.get(output_id).get('situation') or {}).get('analysis_id')
        except ValueError:return None

    def _emit_voice(self,event: dict) -> None:
        if event.get('type')=='permission_response' and event.get('label')=='UNKNOWN':self.note_general_speech()
        if event.get('type') in ('permission_response','delivery','voice_ready','permission_audio_prepared'):self._decision_wakeup.set()
        output_id=event.get('output_id') or event.get('probe_id')
        if event.get('type')=='speaking' and output_id:
            record=self.agent.logger.get(output_id)
            self.emit(dict(type='playback_approved',output_id=output_id,output_kind=record['output_kind'],
                approved_at=record.get('pre_playback_at'),analysis_id=self._output_analysis(output_id),
                pre_playback_situation=record.get('pre_playback_situation')))
        super()._emit_voice(dict(event,analysis_id=self._output_analysis(output_id),
            latest_analysis_id=self._last_analysis,hold_reason=self.block_reason()))

    def note_general_speech(self,source: str = 'conversation') -> None:
        """source='vad': 서버 VAD 발화(TV/다른 사람 음성도 포함될 수 있음). 그 외는 일반 대화 보류."""
        self.bridge.note_user_activity(self.intent_settings.speech_end_hold_seconds if source=='vad' else None)
        self._decision_wakeup.set()

    def submit_user_input(self,submit) -> None:
        self.note_general_speech();super().submit_user_input(submit)

    def handle_text(self,text: str) -> bool:
        if handle_task_command(self,text):return True
        if text.startswith('/proactive ') and self.agent.companion:
            parts=text.split()
            if parts[1:] in (['settings'],['on'],['pause']) or (len(parts)==3 and parts[1]=='level'):
                try:
                    with self.dialogue_lock:
                        preferences=self.agent.companion.preferences
                        if parts[1]=='level':preferences.update(proactive_level=parts[2])
                        elif parts[1] in ('on','pause'):preferences.update(proactive_enabled=parts[1]=='on')
                        if parts[1]=='pause' and self.agent.dialogue:self.agent.dialogue.clear()
                        self.emit(dict(type='companion_settings',**preferences.get()))
                    self._decision_wakeup.set()
                except ValueError as error:self.emit(dict(type='settings_rejected',reason=str(error)))
                return True
        if text=='/intent status':self.emit(self.status());return True
        if text=='/intent end':self.emit(dict(type='scenario_end'));return True
        if text.startswith('/intent scenario '):
            self._scenario=text.split(maxsplit=2)[2][:80];self.emit(dict(type='scenario_start'));return True
        if text.startswith('/intent mark '):
            from .visual_intent import INTENTS
            parts=text.split(maxsplit=4)
            if len(parts)<3 or parts[2] not in INTENTS:
                self.emit(dict(type='marker_rejected',reason='use: /intent mark <intent_enum> [note]'));return True
            self.emit(dict(type='behavior_marker',marker_id=uuid4().hex,source='participant_console_entry',
                occurred_at=utc(self.clock.now()).isoformat(),intent=parts[2],
                note=text.split(maxsplit=3)[3] if len(parts)>3 else '',timing_uncertainty='manual_entry_delay'))
            return True
        if text.startswith('/intent label '):
            parts=text.split(maxsplit=5)
            from .visual_intent import INTENTS
            if len(parts)<5 or parts[2] not in self._analysis_ids or parts[3] not in ('ASK','WAIT','UNKNOWN') or parts[4] not in INTENTS:
                self.emit(dict(type='label_rejected',reason='use: /intent label <analysis_id> ASK|WAIT|UNKNOWN <intent_enum> [note]'));return True
            row=dict(source='participant_console_entry',analysis_id=parts[2],expected_decision=parts[3],
                participant_intent=parts[4],note=parts[5] if len(parts)>5 else '',scenario=self._scenario,
                reviewed_at=utc(self.clock.now()).isoformat())
            with self._event_lock:
                with (self.run_directory/'participant_labels.jsonl').open('a',encoding='utf-8') as handle:handle.write(json.dumps(row,ensure_ascii=False)+'\n')
            self.emit(dict(type='participant_label_saved',analysis_id=parts[2]));return True
        return super().handle_text(text)

    def _create_worker(self):
        return create_intent_worker(self.settings,self.intent_settings.decision_policy)

    def _new_voice(self):
        return LiveIntentVoice(self.devices,self._emit_voice,play=self._play,on_general_speech=self.note_general_speech)

    def _retry_wait(self,attempt: int) -> bool:
        return self.stop.wait(min(30,2**min(attempt,5)))

    def start(self,*,own_sensors: bool = True) -> None:
        if self._started or self._closed or not self.settings.enabled:return
        super().start(own_sensors=own_sensors)
        extra=[]
        # Voice reconnect must not pause the camera/microphone sampling loop.
        if own_sensors:extra.append((self._voice_start,'ProactiveVoiceRecovery'))
        if self.presence.enabled:extra.append((self._presence_loop,'ProactivePresence'))
        if self.retention.enabled:extra.append((self._maintenance_loop,'ProactiveMaintenance'))
        for target,name in extra:
            with self._resource_lock:
                if self.stop.is_set():return
                thread=threading.Thread(target=target,daemon=True,name=name)
                self._threads.append(thread);thread.start()

    def _voice_start(self) -> None:
        if not self._owns_voice:
            # An injected host adapter owns its connection and reconnection policy.
            super()._voice_start();return
        attempt=0
        while not self.stop.is_set():
            voice=self.voice
            try:
                voice.connect()
                if self.stop.is_set():return
                attempt=0
                while not self.stop.wait(1):
                    if not voice._connection_ready():raise ConnectionError('voice_disconnected')
            except Exception as error:
                if self.stop.is_set():return
                self.bridge.invalidate('voice_unavailable')
                self.emit(dict(type='voice_unavailable',error=type(error).__name__))
            finally:
                voice.close()
            if self._retry_wait(attempt):return
            attempt+=1
            with self._resource_lock:
                if self.stop.is_set():return
                with self.dialogue_lock:
                    self.voice=self._new_voice()
                    self.voice.runtime=self.runtime;self.voice.live_service=self
                    self._output=RealtimeOutputAdapter(self.voice.send_event,self.voice.is_ready)
                    if self.agent.dialogue:self.agent.dialogue.clear()
                    if self.agent.companion:
                        self.agent.dialogue=CompanionDialogue(self.voice)

    def _sensor_loop(self) -> None:
        # 장치 의존성이 무거운 센서 모듈은 실제 센서 루프에서만 불러온다.
        if __package__.startswith('mindmate.'):
            from ..proactive_v1.laptop_sensors import LaptopSensors
        else:
            from proactive_v1.laptop_sensors import LaptopSensors
        attempt=0
        while not self.stop.is_set():
            if not self.presence.active():
                # IDLE: 카메라/마이크를 열지 않는다. 마이크 블록이 없으므로 Proactive Realtime 입력 전송도 멈춘다.
                self.frame_error='presence_idle';self.stop.wait(self.presence.settings.poll_seconds);continue
            sensors=None;idle=False
            try:
                sensors=LaptopSensors(self.devices,frame_sink=self.publish_frame)
                self.emit(dict(type='devices_opened',camera_count=1,microphone_count=1))
                camera_ok=audio_ok=time.monotonic()
                while not self.stop.is_set():
                    if not self.presence.active():idle=True;break
                    snapshots,diagnostic=sensors.read(self.voice)
                    for snapshot in snapshots:
                        self.agent.ingest(snapshot)
                        if snapshot.camera_available:self.presence.camera(snapshot.person_count)
                    self._sensor_diagnostic={k:diagnostic.get(k) for k in
                        ('camera_open','visible_faces','visible_bodies','visual_backend','audio_blocks','audio_gap','rms')}
                    now=time.monotonic()
                    if diagnostic.get('camera_open'):camera_ok=now
                    if diagnostic.get('audio_blocks'):audio_ok=now
                    if now-min(camera_ok,audio_ok)>5:raise OSError('sensor_stream_stalled')
                    if diagnostic.get('camera_open') and diagnostic.get('audio_blocks'):attempt=0
                    self.stop.wait(self.devices.camera_interval_seconds)
            except Exception as error:
                with self._scene_lock:
                    self._epoch+=1
                    self.frame_error='sensor_unavailable';self.bridge.invalidate('sensor_unavailable')
                self.buffer.publish(None,self.clock.now(),valid=False)
                self.emit(dict(type='sensor_unavailable',error=type(error).__name__))
            finally:
                if sensors:
                    try:sensors.close()
                    except Exception as error:self.emit(dict(type='sensor_close_error',error=type(error).__name__))
                self.emit(dict(type='devices_closed'))
            if idle:attempt=0;continue
            if self.stop.is_set() or self._retry_wait(attempt):return
            attempt+=1

    def _vlm_loop(self) -> None:
        attempt=0
        try:
            while not self.stop.is_set():
                self._inference_succeeded=False
                try:
                    self._run_model()
                except Exception as error:
                    if self.stop.is_set():return
                    self.model_state='failed';self.bridge.model_ready=False;self.bridge.invalidate('model_failure')
                    self.emit(dict(type='vlm_failed',error=getattr(error,'code',type(error).__name__)))
                finally:
                    self.worker.close()
                # 정상 추론 뒤의 장애는 새 장애 구간이다. 이전 장애의 대기 시간을 이어 쓰지 않는다.
                if self._inference_succeeded:attempt=0
                if self.stop.is_set() or self._retry_wait(attempt):return
                attempt+=1
                with self._resource_lock:
                    if self.stop.is_set():return
                    self.worker=self._create_worker()
        finally:
            self.bridge.model_ready=False
            if self.stop.is_set():self.model_state='stopped'

    def _run_model(self) -> None:
        self.model_state='loading';self.worker.start()
        if self.stop.is_set():return
        self.model_state='ready';self.bridge.model_ready=True
        self.emit(dict(type='vlm_ready',metadata=self.worker.metadata))
        last_at=None;due=0.;self._invalid_results=0
        while not self.stop.is_set():
            now=time.monotonic()
            if now<due and not self._recheck_pending:
                self.stop.wait(min(due-now,.1));continue
            # IDLE이거나 알릴 Task가 없으면 GPU 요청을 보내지 않는다. 모델 서버/연결은 유지한다.
            if not self.presence.active() or not self._work_available:
                self.stop.wait(.2);continue
            frames=self.buffer.latest(self.clock.now())
            if frames is None or frames[-1]['timestamp']==last_at:self.stop.wait(.1);continue
            if self.intent_settings.decision_policy in SCORE_POLICIES and not self._inference_needed():
                self._work_available = False
                continue
            last_at=frames[-1]['timestamp'];ticket=self.begin_analysis(frames)
            due=now+self.settings.inference_interval_seconds
            self.next_analysis_at=utc(self.clock.now())+timedelta(seconds=self.settings.inference_interval_seconds)
            self.inference_requests+=1
            result=self.worker.infer(frames)
            if self.stop.is_set():break
            if result.get('error') or result.get('hit_token_limit'):
                # 형식 오류 한 번은 이 분석만 버린다. 연속되면 worker/서버 장애로 보고 다시 연결한다.
                self._invalid_results+=1
                self.emit(dict(type='vlm_result_invalid',analysis_id=ticket['analysis_id'],consecutive=self._invalid_results,
                               error=str(result.get('error') or 'token_limit')[:80]))
                if self._invalid_results>=self.intent_settings.max_invalid_results:
                    self.accept_result(ticket,result);raise VLMWorkerError('repeated_invalid_result')
            else:
                self._invalid_results=0;self._inference_succeeded=True
            self.accept_result(ticket,result)

    def _decision_loop(self) -> None:
        previous=None;last_status=0.
        while not self.stop.is_set():
            self._decision_wakeup.clear()
            try:
                if isinstance(self.voice,LiveIntentVoice):self.voice.poll_preparation()
                if isinstance(self.voice,LaptopVoice):
                    self.voice.release_stale_output(self.agent.settings.output_ack_timeout_seconds)
                if self.agent.dialogue:self.agent.dialogue.poll()
                self.last_decision=self.agent.tick()
                self._work_available=self._inference_needed()
                if (self.agent.companion is None and isinstance(self.voice,LiveIntentVoice) and not self.agent.permission.active()
                        and self.agent.queue.pending(self.clock.now())):
                    self.voice.prepare_question(self.agent.settings.question_text)
                key=(self.last_decision.action.value,self.last_decision.reason,self.block_reason())
                if key!=previous or time.monotonic()-last_status>=self.settings.status_interval_seconds:
                    self.emit(self.status());previous=key;last_status=time.monotonic()
            except Exception as error:self.emit(dict(type='decision_error',error=type(error).__name__))
            self._decision_wakeup.wait(self.agent.settings.tick_interval_seconds)

    def _inference_needed(self) -> bool:
        """GPU 추론이 발화 판단에 쓰일 수 있을 때만 True. 출력 대기 중에는 재생 직전 재검사를 위해 계속한다."""
        if not self.intent_settings.inference_requires_task:return True
        if not self.presence.active():return False
        agent=self.agent
        if agent.permission.active():return True
        with agent.store.lock:
            pending=agent.store.connection.execute("""SELECT 1 FROM candidates WHERE status='PENDING'
                AND delivery_status IN ('SENDING','ACCEPTED') LIMIT 1""").fetchone()
        if pending:return True
        if agent.companion:
            reason=agent.companion.hold_reason(agent)
            if reason=='direct_output_pending':return True
            if reason:return False
        ready=agent.queue.ready(self.clock.now(),retry_seconds=agent.settings.retry_seconds)
        if agent.companion:ready=[c for c in ready if agent.companion.eligible(c)]
        return bool(ready)

    def _presence_loop(self) -> None:
        """센서 읽기와 시간 경과 전환을 처리한다. 장치 열기 실패는 재실로 가정하지 않고 주기적으로 재시도한다."""
        settings=self.presence.settings;source=self._presence_source;owned=False;opened_at=None
        last_error=False
        try:
            while not self.stop.is_set():
                if source is None and settings.source!='none' and (opened_at is None or time.monotonic()-opened_at>=30):
                    opened_at=time.monotonic()
                    try:source=create_source(settings);owned=True
                    except Exception as error:
                        self.presence.sensor_failed();self.emit(dict(type='presence_sensor_error',error=type(error).__name__))
                if source is not None:
                    try:self.presence.motion(source.read())
                    except Exception:self.presence.sensor_failed()
                elif settings.source!='none':self.presence.sensor_failed()
                if self.presence.sensor_error!=last_error:
                    last_error=self.presence.sensor_error
                    self.emit(dict(type='presence_sensor_error' if last_error else 'presence_sensor_recovered'))
                self.check_presence()
                self.stop.wait(settings.poll_seconds)
        finally:
            if owned and source is not None:
                try:source.close()
                except Exception:pass

    def check_presence(self) -> str:
        """상태가 바뀌었을 때만 기록한다. IDLE로 가면 진행 중 분석과 이전 ASK를 무효화한다."""
        state=self.presence.state()
        if state==self._presence_state:return state
        previous,self._presence_state=self._presence_state,state
        if state==IDLE:
            with self._scene_lock:
                # 늦게 도착한 GPU 응답은 이전 epoch라 사용할 수 없다. 활성화 뒤에는 새 관측이 필요하다.
                self._epoch+=1;self._changed=True;self._awaiting_scene_confirmation=True
                self.frame_error='presence_idle'
            self.bridge.invalidate('presence_idle')
            self.buffer.publish(None,self.clock.now(),valid=False)
            if self.agent.dialogue:self.agent.dialogue.clear()
        self.emit(dict(type='presence_state',state=state,previous=previous,**{k:v for k,v in self.presence.snapshot().items() if k!='state'}))
        self._decision_wakeup.set()
        return state

    def run_maintenance(self,*,force: bool = False) -> dict | None:
        """하루 1회 DB/실행 폴더 정리. 가능하면 IDLE에서 실행한다. 판단 thread와 별도 thread에서 호출한다."""
        idle=self.presence.state()==IDLE if self.presence.enabled else True
        try:
            if not force and not cleanup_due(self.store,self.retention,self.clock.now(),idle=idle):return None
            summary=cleanup_database(self.store,self.retention,self.clock.now())
            summary['run_folders']=cleanup_run_folders(self.run_directory.parent,self.run_directory,self.retention,time.time())
        except Exception as error:
            self.emit(dict(type='maintenance_error',error=type(error).__name__));return None
        with self.agent._lock:self.agent._last_wait=None
        self.emit(dict(type='maintenance_complete',**summary))
        return summary

    def _maintenance_loop(self) -> None:
        while not self.stop.wait(60):
            self.run_maintenance()

    def close(self) -> None:
        if self._closed:return
        with self._resource_lock:self.stop.set()
        self.bridge.closed=True
        self._decision_wakeup.set()
        super().close()
        if self._preferences_store is not None and self._preferences_store is not self.store:
            def close_preferences():
                for worker in self._threads:worker.join()
                self._preferences_store.close()
            if any(worker.is_alive() for worker in self._threads):
                threading.Thread(target=close_preferences,daemon=True,name='CompanionSettingsCleanup').start()
            else:self._preferences_store.close()
        self.emit(dict(type='live_closed',model_process_exited=self.worker.process is None or self.worker.process.poll() is not None,
                       threads_alive=[t.name for t in self._threads if t.is_alive()]))
