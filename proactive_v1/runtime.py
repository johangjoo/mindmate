"""MindMate 연결과 JSONL 실행 진입점. 인식/재생 구현은 호스트가 제공한다."""

import argparse
from collections import OrderedDict
from datetime import datetime
import json
import math
from pathlib import Path
import sys
import threading
from typing import Any, Callable

from .agent import ProactiveAgent
from .clock import SystemClock, utc
from .config import Settings
from .memory import MockMemoryAdapter, RemoteMemoryAdapter
from .models import CandidateStatus, DeliveryReceipt, DeliveryStatus, InterventionMessage, jsonable
from .output import CallbackOutputAdapter, RealtimeOutputAdapter
from .storage import DecisionLogger, SQLiteStore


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


def main() -> None:
    """단일 실행 명령: demo 또는 실제 센서/출력 호스트와 연결할 JSONL 프로세스."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="MindMate 허용 질문 기반 Proactive 파이프라인")
    parser.add_argument("--demo", action="store_true", help="같은 파이프라인을 합성 입력으로 실행")
    parser.add_argument("--live", action="store_true", help="노트북 카메라/마이크/스피커로 같은 파이프라인 실행")
    parser.add_argument("--devices", action="store_true", help="노트북 장치 목록")
    parser.add_argument("--check-devices", action="store_true", help="실제 장치 표본 검사, 클라우드 전송 없음")
    parser.add_argument("--check-speaker", action="store_true", help="스피커 짧은 시험음, 클라우드 전송 없음")
    parser.add_argument("--preview", action="store_true", help="실장치 카메라/판단/저장 기록 화면")
    parser.add_argument("--dashboard", action="store_true", help="저장 기록 화면, --live와 함께 쓰면 실시간 화면")
    parser.add_argument("--laptop-settings", default=str(ROOT / "laptop_settings.json"))
    parser.add_argument("--duration", type=float, help="실장치 실행 시간(초), 기본은 Ctrl+C까지")
    parser.add_argument("--trial-reminder", action="store_true", help="실장치 연결 시험용 합성 기억, 별도 DB 사용")
    parser.add_argument("--db", help="proactive_v1 내부 SQLite 경로")
    parser.add_argument("--settings", default=str(ROOT / "settings.json"))
    parser.add_argument("--memory-file", help="원격 기억 대신 읽을 JSON 사실 목록")
    parser.add_argument("--user-id", help="기본은 기존 MindMate 설정의 사용자 ID")
    parser.add_argument("--metrics", action="store_true")
    parser.add_argument("--export", help="내부 JSONL 출력 경로")
    parser.add_argument("--target", choices=("permission", "timing", "question_timing", "notification_timing", "helpfulness", "all"), default="permission")
    args = parser.parse_args()
    if args.dashboard and not args.live:
        if args.demo or args.metrics or args.export or args.devices or args.check_devices or args.check_speaker or args.trial_reminder or args.memory_file:
            parser.error("저장 기록 화면에는 --db와 선택적 --duration을 사용하세요.")
        if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
            parser.error("duration은 양의 유한한 초 값이어야 합니다.")
        from .dashboard import run_dashboard
        try:
            run_dashboard(local_path(args.db or "runtime/agent.sqlite3"), duration=args.duration)
        except KeyboardInterrupt:
            pass
        except (RuntimeError, ValueError, OSError, ImportError) as exc:
            parser.error(str(exc))
        return
    if args.live or args.devices or args.check_devices or args.check_speaker:
        if args.demo or args.metrics or args.export:
            parser.error("노트북 실행/진단은 demo/metrics/export와 함께 사용하지 않습니다.")
        if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
            parser.error("duration은 양의 유한한 초 값이어야 합니다.")
        from .laptop import run_laptop
        try:
            run_laptop(args)
        except KeyboardInterrupt:
            pass
        except (RuntimeError, ValueError, OSError, ImportError) as exc:
            parser.error(str(exc))
        return
    if args.trial_reminder or args.duration:
        parser.error("trial-reminder/duration은 --live와 함께 사용합니다.")
    if args.demo:
        from .demo import run_demo
        print(json.dumps(run_demo(args.db or ":memory:", args.export), ensure_ascii=False))
        return
    store = SQLiteStore(local_path(args.db or "runtime/agent.sqlite3"))
    stop_event, worker = threading.Event(), None
    write_lock = threading.Lock()

    def write(event: dict[str, Any]) -> None:
        with write_lock:
            print(json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)

    def request_output(message: InterventionMessage) -> DeliveryReceipt:
        write({"type": "output_request", **jsonable(message)})
        return DeliveryReceipt(DeliveryStatus.ACCEPTED, "호스트 출력 요청. 실제 재생 ACK 대기")

    try:
        logger = DecisionLogger(store)
        if args.metrics or args.export:
            if args.export:
                rows = logger.export_training_data(local_path(args.export), target=args.target, labelled_only=args.target != "all")
                write({"exported_rows": len(rows)})
            if args.metrics:
                write(logger.metrics())
            return
        settings = Settings.from_json(args.settings)
        if args.memory_file:
            facts = json.loads(Path(args.memory_file).read_text(encoding="utf-8-sig"))
            if not isinstance(facts, list) or not all(isinstance(fact, dict) for fact in facts):
                raise ValueError("memory-file은 JSON 사실 객체 목록이어야 합니다.")
            memory = MockMemoryAdapter(facts)
        else:
            if __package__.startswith("mindmate."):
                from ..config import DEFAULT_USER_ID
            else:
                from config import DEFAULT_USER_ID
            memory = RemoteMemoryAdapter.from_mindmate(args.user_id or DEFAULT_USER_ID)
        runtime = ProactiveRuntime(ProactiveAgent(memory, CallbackOutputAdapter(request_output), store, SystemClock(), settings))
        runtime.on_error = lambda error: write({"type": "runtime_error", "error": error})
        worker = threading.Thread(target=runtime.run, args=(stop_event,), name="ProactiveDecisionLoop")
        worker.start()
        for line in sys.stdin:
            try:
                write({"type": "event_result", **runtime.handle_event(json.loads(line))})
            except (ValueError, TypeError, KeyError) as exc:
                write({"type": "invalid_event", "error": type(exc).__name__})
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        if worker:
            worker.join()
        store.close()
