from __future__ import annotations

"""관찰에서 최종 행동까지의 순서를 연결하는 애플리케이션 핵심 파이프라인."""

import json
from pathlib import Path
from typing import Any

from .config import Settings
from .events import EventDetector
from .models import Decision, Observation, Situation, Trigger, jsonable
from .policy import InterventionPolicy
from .reasoning import SituationComposer
from .state import TemporalState
from .triggers import TriggerEngine


class ProactivePipeline:
    """Event → Trigger → Situation → Decision 단계를 순서대로 실행합니다."""
    def __init__(self, settings: Settings, memory: dict[str, Any] | None = None, *, write_log: bool = True):
        self.settings = settings
        self.memory = memory if memory is not None else self._load_memory(settings.project_path("memory"))
        self.state = TemporalState()
        self.events = EventDetector(settings.thresholds)
        self.triggers = TriggerEngine(settings.thresholds)
        self.composer = SituationComposer()
        self.policy = InterventionPolicy(settings.thresholds["intervention_cooldown_seconds"])
        self.write_log = write_log

    def process(self, observation: Observation) -> tuple[list, list[Trigger], Situation, Decision]:
        """관찰 하나를 처리하고 각 중간 결과와 최종 결정을 모두 반환합니다.

        중간 결과를 반환하는 이유는 UI, 로그, 테스트에서 판단 근거를 추적할 수
        있게 하기 위해서입니다. 단계 순서를 바꾸면 누적 state 의미가 달라집니다.
        """
        events = self.events.update(observation, self.state)
        triggers = self.triggers.evaluate(observation, events, self.state, self.memory)
        situation = self.composer.compose(triggers)
        decision = self.policy.decide(situation, triggers, self.state, self.memory, observation.timestamp)
        if self.write_log:
            self._log({"observation": observation, "events": events, "triggers": triggers, "situation": situation, "decision": decision})
        return events, triggers, situation, decision

    @staticmethod
    def _load_memory(path: Path) -> dict[str, Any]:
        """기억 파일이 없거나 깨졌을 때도 빈 데이터로 계속 실행합니다."""
        try:
            with path.open(encoding="utf-8") as file:
                return json.load(file)
        except (OSError, json.JSONDecodeError):
            # 기억 저장소 장애가 센서 파이프라인 전체를 멈추게 하지 않는다.
            return {"schedules": [], "memories": [], "preferences": {}}

    def _log(self, payload: dict[str, Any]) -> None:
        """프레임 처리 결과를 한 줄에 JSON 하나인 JSONL 형식으로 추가합니다."""
        path = self.settings.project_path("log")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(jsonable(payload), ensure_ascii=False) + "\n")
