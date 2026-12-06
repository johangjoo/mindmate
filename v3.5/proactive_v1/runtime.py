"""센서·음성 이벤트를 기기 알림 에이전트에 연결한다."""
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
import threading
from typing import Any, Callable

from .agent import ProactiveAgent
from .clock import SystemClock, utc
from .config import Settings
from .memory import RemoteMemoryAdapter
from .models import CandidateStatus, jsonable
from .output import RealtimeOutputAdapter
from .storage import SQLiteStore


ROOT = Path(__file__).resolve().parent


def local_path(value: str) -> Path:
    """운영 명령이 쓰는 DB/JSONL은 proactive_v1 내부로 제한한다. 외부 파일을 덮어쓰지 않는다."""
    path = (ROOT / value).resolve()
    if not path.is_relative_to(ROOT) or path == ROOT:
        raise ValueError("출력 경로는 proactive_v1 내부 파일이어야 합니다.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class ProactiveRuntime:
    """센서/재생/발화 이벤트를 한 Agent에 전달한다. 일반 대화의 '네'를 자동 사용하지 않는다."""

    def __init__(self, agent: ProactiveAgent, on_error: Callable[[str], None] | None = None) -> None:
        self.agent = agent
        self.on_error = on_error
        self._lock = threading.RLock()
        self._turns: OrderedDict[str, tuple[str, datetime]] = OrderedDict()
        self._outputs: OrderedDict[str, str] = OrderedDict()

    @classmethod
    def from_mindmate(cls, send_event: Callable[[dict[str, Any]], None], is_ready: Callable[[], bool],
                      *, db_path: str = "runtime/agent.sqlite3", settings: Settings | None = None,
                      user_id: str | None = None) -> "ProactiveRuntime":
        """기존 기억/송신 함수를 주입한다. 기존 앱이나 인식 코드 파일을 수정하지 않는다."""
        if not user_id:
            if __package__.startswith("mindmate."):
                from ..config import DEFAULT_USER_ID
            else:
                from config import DEFAULT_USER_ID
            user_id = DEFAULT_USER_ID
        memory = RemoteMemoryAdapter.from_mindmate(user_id)
        store = SQLiteStore(local_path(db_path))
        try:
            return cls(ProactiveAgent(memory, RealtimeOutputAdapter(send_event, is_ready), store, SystemClock(), settings))
        except BaseException:
            store.close()
            raise

    @staticmethod
    def _text(event: dict[str, Any], key: str) -> str:
        value = event.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key}에는 비어 있지 않은 문자열이 필요합니다.")
        return value

    def handle_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """JSONL 또는 호스트 이벤트 계약. 잘못된 입력을 bool/NO로 강제 변환하지 않는다."""
        if not isinstance(event, dict):
            raise ValueError("이벤트는 JSON 객체여야 합니다.")
        kind = event.get("type")
        if kind == "sensor":
            accepted = self.agent.ingest(event.get("snapshot"))
            return {"accepted": accepted, "error": self.agent.context.last_error}
        if kind == "permission":
            response_id = self._text(event, "response_id")
            at = event.get("timestamp")
            if at is not None and not isinstance(at, str):
                raise ValueError("timestamp는 시간대가 있는 ISO 시각이어야 합니다.")
            return jsonable(self.agent.handle_permission(self._text(event, "probe_id"), self._text(event, "text"),
                response_id=response_id, responded_at=datetime.fromisoformat(at) if at else None))
        if kind == "playback_start":
            return {"allowed": self.agent.prepare_playback(self._text(event, "output_id"))}
        if kind == "delivery":
            if type(event.get("delivered")) is not bool:
                raise ValueError("delivered는 JSON true/false여야 합니다.")
            self.agent.confirm_delivery(self._text(event, "output_id"), delivered=event["delivered"])
            return {"accepted": True}
        if kind == "completion":
            return {"completed": self.agent.handle_completion(self._text(event, "candidate_id"), self._text(event, "text"))}
        if kind == "feedback":
            self.agent.record_feedback(self._text(event, "output_id"), self._text(event, "text"),
                                       timing_label=event.get("timing_label"), helpfulness_label=event.get("helpfulness_label"),
                                       question_timing_label=event.get("question_timing_label"),
                                       notification_timing_label=event.get("notification_timing_label"))
            return {"accepted": True}
        if kind == "tick":
            return jsonable(self.agent.tick())
        if kind == "metrics":
            return self.agent.logger.metrics()
        if kind == "cancel":
            return {"cancelled": self.agent.queue.set_status(self._text(event, "candidate_id"), CandidateStatus.CANCELLED)}
        raise ValueError("type은 sensor/permission/playback_start/delivery/completion/feedback/tick/metrics/cancel 중 하나여야 합니다.")

    def on_realtime_event(self, event: dict[str, Any]) -> dict[str, Any] | None:
        """발화 시작 때 질문 ID를 고정한다. 늦게 도착한 전사를 새 질문에 붙이지 않는다.

        서버의 response.done를 스피커 재생 완료로 처리하지 않는다. 재생기는 별도 ACK를 보내야 한다.
        async 호스트는 이 동기 콜백을 worker thread에서 호출한다.
        """
        with self._lock:
            kind = event.get("type")
            item_id = event.get("item_id")
            if kind == "input_audio_buffer.speech_started" and isinstance(item_id, str):
                active = self.agent.permission.active()
                started_at = utc(self.agent.clock.now())
                if (active and active["state"] == "AWAITING_RESPONSE"
                        and self.agent.permission.begin_response(active['probe_id'], item_id, started_at)):
                    self._turns[item_id] = (active["probe_id"], started_at)
                    if len(self._turns) > 32:
                        self._turns.popitem(last=False)
            elif kind == "conversation.item.input_audio_transcription.completed" and item_id in self._turns:
                probe_id, started_at = self._turns.pop(item_id)
                transcript = event.get('transcript')
                if not isinstance(transcript, str) or not transcript.strip():
                    self.agent.permission.transcription_failed(probe_id, item_id)
                    return {'probe_id': probe_id, 'accepted': False, 'label': 'UNKNOWN', 'reason': '음성 전사가 비어 있어 YES/NO를 판독하지 못했습니다.'}
                return jsonable(self.agent.handle_permission(probe_id, transcript,
                                                            response_id=item_id, responded_at=started_at, response_method='VOICE'))
            elif kind == 'conversation.item.input_audio_transcription.failed' and item_id in self._turns:
                probe_id, _ = self._turns.pop(item_id)
                self.agent.permission.transcription_failed(probe_id, item_id)
            elif kind == "response.created":
                response = event.get("response", {})
                metadata = response.get("metadata") or {}
                if response.get("id") and metadata.get("proactive_output_id"):
                    self._outputs[response["id"]] = metadata["proactive_output_id"]
                    if len(self._outputs) > 32:
                        self._outputs.popitem(last=False)
        return None

    def output_for_response(self, response_id: str) -> str | None:
        """오디오 재생기가 response_id로 prepare_playback/confirm_delivery할 output_id를 얻는다."""
        with self._lock:
            return self._outputs.get(response_id)

    def run(self, stop_event: threading.Event) -> None:
        """센서가 멈춰도 TTL/응답 timeout을 재평가한다. 호스트 worker thread에서 실행한다."""
        while not stop_event.is_set():
            try:
                self.agent.tick()
            except Exception as exc:
                if self.on_error:
                    self.on_error(type(exc).__name__)
                else:
                    raise
            stop_event.wait(self.agent.settings.tick_interval_seconds)
