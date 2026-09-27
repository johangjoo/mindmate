"""향후 Realtime 연결을 교체할 유일한 경계. 현재는 네트워크 호출 없이 출력만 한다."""

import json
from dataclasses import dataclass, asdict
from datetime import datetime
from uuid import uuid4


@dataclass(frozen=True)
class ConversationRequest:
    event_id: str
    occurred_at: str
    target_id: int
    event_type: str
    dwell_seconds: float
    evidence: dict
    quality: str
    instruction: str


def build_request(sample, dwell_seconds, instruction):
    return ConversationRequest(str(uuid4()), datetime.now().astimezone().isoformat(),
                               sample.target_id, "sustained_robot_attention", dwell_seconds,
                               sample.features, sample.quality, instruction)


def emit_conversation_request(event: ConversationRequest) -> None:
    """이 함수 본문을 추후 Realtime 어댑터로 교체한다. API/TTS는 아직 연결하지 않음."""
    print(f"\n[CONVERSATION_REQUEST {event.event_id}]\n{event.instruction}\n", flush=True)


class EventLog:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("a", encoding="utf-8", buffering=1)

    def write(self, kind, **data):
        self.file.write(json.dumps({"time": datetime.now().astimezone().isoformat(), "kind": kind, **data}, ensure_ascii=False) + "\n")

    def close(self):
        self.file.close()
