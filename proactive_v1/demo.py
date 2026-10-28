"""실제 장치·키·네트워크가 필요 없는 가상 시간 데모: python -m proactive_v1.demo."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .agent import ProactiveAgent
from .clock import FakeClock
from .config import Settings
from .memory import MockMemoryAdapter
from .models import DecisionAction, SensorSnapshot
from .output import MockOutputAdapter
from .storage import SQLiteStore


def _local_path(value: str) -> Path:
    """CLI가 생성하는 합성 DB/데이터셋은 이 모듈 폴더 안에만 저장한다."""
    root = Path(__file__).resolve().parent
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError("데모 출력 경로는 proactive_v1 폴더 내부여야 합니다.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def run_demo(db_path: str = ":memory:", export_path: str | None = None) -> dict:
    """운영과 같은 Agent로 거절→대기→새 질문→허용→알림→평가→완료를 재현한다."""
    clock = FakeClock(datetime(2026, 10, 15, 3, tzinfo=timezone.utc))
    memory = MockMemoryAdapter([{
        "memory_id": "synthetic-presentation", "memory_type": "task", "importance": 5,
        "content": "내일 오전 9시에 발표가 있는데 자료를 아직 완성하지 못했어.",
        "created_at": clock.now().isoformat(), "event_time": "2026-10-16",
    }])
    output = MockOutputAdapter()
    store = SQLiteStore(":memory:" if db_path == ":memory:" else _local_path(db_path))
    try:
        agent = ProactiveAgent(memory, output, store, clock, Settings(require_sound_features=True))
        agent.sensor_profile = {"profile_version": "mock-audio-v2", "synthetic": True}
        agent.ingest(SensorSnapshot(clock.now(), person_count=1, speech_activity=False, sound_rms=.002, activity_state="work"))
        busy = agent.tick()
        for _ in range(6):
            clock.advance(1)
            agent.ingest(SensorSnapshot(clock.now(), person_count=1, speech_activity=False, sound_rms=.002, activity_state="break"))
        first_question = agent.tick()
        actions = [busy.action.value, first_question.action.value]
        notification = None
        if first_question.action == DecisionAction.ASK_PERMISSION:
            agent.handle_permission(first_question.probe_id, "지금 바빠", response_id="demo-no")
            actions.append(agent.tick().action.value)
            # 실제 시간을 기다리지 않는다. 거절 뒤 재질문 대기 시간만 가상으로 전진한다.
            clock.advance(601)
            agent.ingest(SensorSnapshot(clock.now(), person_count=1, speech_activity=False, sound_rms=.002, activity_state="work"))
            for _ in range(6):
                clock.advance(1)
                agent.ingest(SensorSnapshot(clock.now(), person_count=1, speech_activity=False, sound_rms=.002, activity_state="break"))
            second_question = agent.tick()
            actions.append(second_question.action.value)
            agent.handle_permission(second_question.probe_id, "네", response_id="demo-yes")
            notification = agent.tick()
            actions.append(notification.action.value)
            agent.record_feedback(notification.decision_id, "도움은 되었지만 지금은 방해되었음",
                                  timing_label="NO", helpfulness_label="YES")
            agent.handle_completion(notification.candidate_id, "그거 이미 끝냈어.")
        completed = agent.tick()
        actions.append(completed.action.value)
        training = agent.logger.export_training_data(_local_path(export_path) if export_path else None)
        return {
            "mode": "MOCK", "actions": actions,
            "permission_labels": [row["label"] for row in training], "training_rows": len(training),
            "messages": [{"kind": message.kind.value, "content": message.content} for message in output.messages],
            "metrics": agent.logger.metrics(),
            "persistent_replay": db_path != ":memory:" and not output.messages,
        }
    finally:
        store.close()


def main() -> None:
    # Windows의 cp949 기본 출력에서도 한국어/유니코드 결과가 깨지지 않도록 통일한다.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="MindMate Proactive V1 Mock 데모")
    parser.add_argument("--json", action="store_true", help="검증용 JSON 결과")
    parser.add_argument("--db", default=":memory:", help="선택: runtime/demo.sqlite3 등 내부 DB 경로")
    parser.add_argument("--export", help="선택: runtime/training.jsonl 등 내부 데이터셋 경로")
    args = parser.parse_args()
    try:
        report = run_demo(args.db, args.export)
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
        return
    print("MindMate Proactive V1 — Mock Memory / Sensor / Output, 가상 시간")
    print("질문 → 거절/대기 → 새 질문 → 허용/알림 → 완료:", " → ".join(report["actions"]))
    for message in report["messages"]:
        print(f"Mock {message['kind']}:", message["content"])
    print("실제 응답으로 붙인 합성 허용 레이블:", report["permission_labels"])
    print("수집 지표:", json.dumps(report["metrics"], ensure_ascii=False))
    if report["persistent_replay"]:
        print("저장된 전달/완료 기록을 복구하여 같은 후보를 반복 전달하지 않았습니다.")


if __name__ == "__main__":
    main()
