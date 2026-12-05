"""선택적 격리 경로: VLM Decision → 기존 Task/허락/ACK. 장치를 열지 않는다."""
from dataclasses import dataclass
from datetime import datetime,timedelta,time,timezone
import json
import math
from pathlib import Path
import threading

# V1 공용 모듈 재사용. mindmate 패키지 실행(main.py 패키지 모드)과 프로젝트 루트 실행을 모두 지원한다.
if __package__.startswith('mindmate.'):
    from ..proactive_v1.agent import ProactiveAgent
    from ..proactive_v1.clock import utc
    from ..proactive_v1.config import Settings
    from ..proactive_v1.models import Prediction,PredictionValue,SensorSnapshot
else:
    from proactive_v1.agent import ProactiveAgent
    from proactive_v1.clock import utc
    from proactive_v1.config import Settings
    from proactive_v1.models import Prediction,PredictionValue,SensorSnapshot
from .visual_intent import parse_intent
from .intent_protocol import POLICIES, SCORE_POLICIES
from .score_policy import evaluate


@dataclass(frozen=True,slots=True)
class IntentBridgeSettings:
    enabled: bool = False
    route: str = 'visual_intent_experimental'
    observation_max_age_seconds: float = 10.0
    conversation_hold_seconds: float = 15.0
    dnd_start: str = ''
    dnd_end: str = ''
    timezone_offset_hours: float = 9.0
    observation_window_seconds: float = 10.0
    frame_sampling: str = 'uniform'
    analysis_interval_seconds: float = .1
    scene_change_threshold: float = .04
    max_scene_rechecks: int = 3
    max_pixels: int = 262144
    max_new_tokens: int = 160
    voice_recheck_timeout_seconds: float = 8.0
    save_test_frames: bool = False
    decision_policy: str = 'focus_aware'
    focus_scene_change_threshold: float = .08
    max_invalid_results: int = 3          # 연속 형식 오류가 이 수에 이르면 worker/연결을 다시 만든다.
    inference_requires_task: bool = False  # True: 지금 전달 가능한 Task가 있을 때만 GPU 추론을 요청한다.
    # 소리 크기(RMS)만으로 발화를 막지 않는다. 사람 음성 여부는 Realtime 서버 VAD(speech_active)로 판단한다.
    block_on_sound_rms: bool = False
    # 서버 VAD 발화 종료 뒤 짧게 기다렸다가 다시 판단한다. 텍스트/허락 응답 등 일반 대화는 conversation_hold_seconds.
    speech_end_hold_seconds: float = 3.0

    def __post_init__(self) -> None:
        if type(self.block_on_sound_rms) is not bool:raise ValueError('block_on_sound_rms must be bool')
        if (type(self.speech_end_hold_seconds) not in (int,float) or not math.isfinite(self.speech_end_hold_seconds)
                or not 0<=self.speech_end_hold_seconds<=60):raise ValueError('invalid speech_end_hold_seconds')
        if (type(self.observation_max_age_seconds) in (int,float) and math.isfinite(self.observation_max_age_seconds)
                and self.observation_max_age_seconds>60):raise ValueError('observation_max_age_seconds must be <= 60')
        if type(self.max_invalid_results) is not int or not 1<=self.max_invalid_results<=20:
            raise ValueError('invalid max_invalid_results')
        if type(self.inference_requires_task) is not bool:raise ValueError('inference_requires_task must be bool')
        if type(self.enabled) is not bool or self.route not in ('legacy','visual_intent_experimental'):
            raise ValueError('invalid route/enabled')
        if type(self.save_test_frames) is not bool:raise ValueError('save_test_frames must be bool')
        if self.decision_policy not in POLICIES:raise ValueError('invalid decision policy')
        if (type(self.focus_scene_change_threshold) not in (int,float)
                or not math.isfinite(self.focus_scene_change_threshold)
                or not 0<self.focus_scene_change_threshold<=1):raise ValueError('invalid focus scene threshold')
        if self.observation_window_seconds not in (5,10):raise ValueError('window must be 5 or 10 seconds')
        if self.frame_sampling not in ('uniform','recent'):raise ValueError('invalid frame sampling')
        for value in (self.analysis_interval_seconds,self.scene_change_threshold):
            if type(value) not in (int,float) or not math.isfinite(value) or value<=0:raise ValueError('invalid live interval/threshold')
        if self.scene_change_threshold>1:raise ValueError('invalid scene threshold')
        if type(self.max_scene_rechecks) is not int or not 1<=self.max_scene_rechecks<=10:raise ValueError('invalid rechecks')
        if type(self.max_pixels) is not int or not 65536<=self.max_pixels<=262144:raise ValueError('invalid pixels')
        if type(self.max_new_tokens) is not int or not 128<=self.max_new_tokens<=640:raise ValueError('invalid tokens')
        if type(self.voice_recheck_timeout_seconds) not in (int,float) or not 0<self.voice_recheck_timeout_seconds<=10:
            raise ValueError('voice recheck must be bounded to 0..10 seconds')
        for value in (self.observation_max_age_seconds,self.conversation_hold_seconds):
            if type(value) not in (int,float) or not math.isfinite(value) or value<=0:raise ValueError('invalid interval')
        if not -12<=self.timezone_offset_hours<=14:raise ValueError('invalid timezone')
        if bool(self.dnd_start)!=bool(self.dnd_end):raise ValueError('DND pair required')
        for value in (self.dnd_start,self.dnd_end):
            if value:time.fromisoformat(value)

    @classmethod
    def from_json(cls,path: str | Path) -> 'IntentBridgeSettings':
        return cls(**json.loads(Path(path).read_text(encoding='utf-8-sig')))

    @property
    def effective_scene_change_threshold(self) -> float:
        return self.scene_change_threshold if self.decision_policy=='rest_only' else self.focus_scene_change_threshold


class VisualIntentPredictor:
    def __init__(self,bridge,settings: Settings) -> None:
        self.bridge,self.settings=bridge,settings

    def predict(self,f) -> Prediction:
        ages=(f.camera_data_age_sec,f.audio_data_age_sec,f.sound_data_age_sec)
        if any(age is None or not 0<=age<=self.settings.sensor_max_age_seconds for age in ages):
            return Prediction(PredictionValue.UNKNOWN,'최신 공유 센서 관측 부족')
        if f.person_count!=1 or f.person_present is not True or f.speech_active_now is not False:
            return Prediction(PredictionValue.NO,'부재/다중 인물/현재 발화로 보류')
        # 타이핑/생활 소음은 서버 VAD가 발화로 판단하지 않으면 차단하지 않는다. 이전 동작은 설정으로만 켠다.
        if self.bridge.settings.block_on_sound_rms and (f.sound_rms_now is None or f.sound_rms_now>=self.settings.sound_block_rms):
            return Prediction(PredictionValue.NO,'현재 소리 크기로 보류')
        p,blocked=self.bridge.decision_snapshot()
        if blocked:return Prediction(PredictionValue.UNKNOWN,blocked)
        if p is None:return Prediction(PredictionValue.UNKNOWN,'관측이 동시에 무효화되었습니다.')
        if self.bridge.settings.decision_policy in SCORE_POLICIES:
            # decision_snapshot은 같은 관측의 점수·집중 상태까지 원자적으로 검사한다.
            return Prediction(PredictionValue.YES, '개입 적합도 통과 · ' + p['reason'])
        return Prediction(PredictionValue.YES if p['decision']=='ASK_PERMISSION' else PredictionValue.NO,
                          'VLM 원문 결정: '+p['decision']+'; '+p['reason'])


class VisualIntentBridge:
    """호스트가 memory/output/공유 센서와 session을 제공한다. 휴식 투표를 재적용하지 않는다."""
    def __init__(self,settings: IntentBridgeSettings,*,session,memory,output,store,clock,
                 agent_settings: Settings | None = None) -> None:
        self.settings,self.session,self.store,self.clock=settings,session,store,clock
        self._lock=threading.RLock();self._last_at=None;self._current=None;self._user_at=None;self._user_until=None
        self.model_ready=True;self.closed=False
        with store.transaction():
            store.connection.execute('''CREATE TABLE IF NOT EXISTS visual_intent_observations
                (id INTEGER PRIMARY KEY,captured_at TEXT NOT NULL,received_at TEXT NOT NULL,
                 applied INTEGER NOT NULL,payload TEXT NOT NULL)''')
        policy=agent_settings or Settings(require_sound_features=True)
        self.agent=ProactiveAgent(memory,output,store,clock,policy,
            predictor=VisualIntentPredictor(self,policy),intervention_gate=self.block_reason,situation_provider=self.situation)
        self.agent.sensor_profile={'profile_version':'visual-intent-experimental-v1','raw_recording':False}

    def ingest(self,snapshot: SensorSnapshot) -> bool:
        return self.agent.ingest(snapshot)

    def note_user_activity(self,hold_seconds: float | None = None) -> None:
        """일반 대화 보류를 시작한다. 짧은 VAD 보류가 남아 있는 긴 대화 보류를 줄이지 않는다."""
        with self._lock:
            now=utc(self.clock.now());self._user_at=now
            until=now+timedelta(seconds=self.settings.conversation_hold_seconds if hold_seconds is None else hold_seconds)
            if self._user_until is None or until>self._user_until:self._user_until=until

    def invalidate(self,reason: str) -> None:
        with self._lock:self._current=None

    def accept(self,raw: str,captured_at: datetime,metadata: dict) -> bool:
        result=parse_intent(raw, decision_policy=self.settings.decision_policy)
        at=utc(captured_at);now=utc(self.clock.now())
        with self._lock:
            newer=self._last_at is None or at>self._last_at
            valid_age=0<=(now-at).total_seconds()<=self.settings.observation_max_age_seconds
            applied=newer and valid_age and result.error is None
            if newer:
                if at<=now:self._last_at=at
                self._current=dict(prediction=result.prediction(),raw=raw,at=at,issues=list(result.issues)) if applied else None
            payload=dict(raw=raw,prediction=result.prediction(),error=result.error,issues=result.issues,
                         metadata=metadata,intent_is_hypothesis=True)
        # Agent의 재생 검사도 SQLite를 사용한다. bridge lock을 잡고 DB lock을 기다리지 않는다.
        with self.store.transaction():
            self.store.connection.execute('INSERT INTO visual_intent_observations (captured_at,received_at,applied,payload) VALUES (?,?,?,?)',
                (at.isoformat(),now.isoformat(),int(applied),json.dumps(payload,ensure_ascii=False,allow_nan=False)))
        return applied

    def latest(self) -> dict | None:
        with self._lock:return dict(self._current['prediction']) if self._current else None

    def _proactive_level(self) -> str:
        if self.settings.decision_policy in SCORE_POLICIES and self.agent.companion:
            # DB 잠금은 항상 bridge 잠금 밖에서 얻는다 (재생 스레드는 DB를 먼저 잡는다).
            return self.agent.companion.preferences.get()['proactive_level']
        return 'medium'

    def decision_snapshot(self) -> tuple[dict | None,str | None]:
        level = self._proactive_level()
        with self._lock:return self.latest(),self._block_reason(level)

    def situation(self) -> dict:
        level = self._proactive_level()
        with self._lock:
            current=self._current
            situation = dict(route=self.settings.route,decision_policy=self.settings.decision_policy,model_decision=self.latest(),
                observation_at=current['at'].isoformat() if current else None,
                raw=current['raw'] if current else None,validation_issues=current['issues'] if current else [],
                intent_is_hypothesis=True,rest_vote_policy_applied=False)
            if current and self.settings.decision_policy in SCORE_POLICIES:
                p = current['prediction']
                verdict = evaluate(p['score'], p['attention'], level)
                situation['score_policy'] = dict(proactive_level=level, threshold=verdict.threshold,
                                                  passed=verdict.passed, reason=verdict.reason)
            return situation

    def block_reason(self) -> str | None:
        return self._block_reason(self._proactive_level())

    def _block_reason(self, level: str) -> str | None:
        with self._lock:
            now=utc(self.clock.now());s=self.settings
            if not s.enabled or s.route!='visual_intent_experimental' or self.closed or not self.model_ready:
                return '의도 추론 실험 경로 비활성 또는 모델 미준비'
            if (not self.session.is_connected or not self.session.is_session_configured or self.session.is_responding
                    or getattr(self.session,'agent_mode_switch_requested',False)):
                return '본 앱 연결/일반 대화 상태로 보류'
            if self._user_until is not None and self._user_at is not None and self._user_at<=now<self._user_until:
                return '일반 대화 뒤 대기'
            if self.dnd_active():return 'DND'
            if self._current is None:return '유효한 의도 관측 없음'
            if not 0<=(now-self._current['at']).total_seconds()<=s.observation_max_age_seconds:return '의도 관측 만료'
            if s.decision_policy in SCORE_POLICIES:
                p = self._current['prediction']
                quality = '관측 설명 길이 오류' if 'length_contract' in self._current['issues'] else None
                return evaluate(p.get('score'), p.get('attention'), level, block_reason=quality).reason
            if any(issue in self._current['issues'] for issue in ('review_attention_ask','review_engaged_ask','review_unknown_ask','review_ending_ask','length_contract')):
                return 'VLM 일관성 검토 필요; 원문 Decision 보존'
            if (s.decision_policy=='rest_only' and
                    self._current['prediction']['intent'] not in ('TAKING_BREAK','RESTING')):
                return '휴식 전용 정책: 명확한 휴식 근거 대기'
            if self._current['prediction']['decision']!='ASK_PERMISSION':return 'VLM WAIT'
            return None

    def dnd_active(self) -> bool:
        """다른 보류 사유에 가려지지 않도록 DND를 독립 조회한다."""
        s=self.settings
        if not s.dnd_start:return False
        local=utc(self.clock.now()).astimezone(timezone(timedelta(hours=s.timezone_offset_hours))).time().replace(tzinfo=None)
        start,end=time.fromisoformat(s.dnd_start),time.fromisoformat(s.dnd_end)
        return start<=local<end if start<end else local>=start or local<end


def select_visual_intent_bridge(settings: IntentBridgeSettings,**dependencies) -> VisualIntentBridge | None:
    """legacy 선택 시 기존 서비스를 호출자가 그대로 유지한다. 기본 활성화는 하지 않는다."""
    return None if settings.route=='legacy' else VisualIntentBridge(settings,**dependencies)
