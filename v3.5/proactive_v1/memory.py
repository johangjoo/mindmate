"""기존 사실 검색 API를 연결하고 명확한 일정/미완료 작업만 후보로 변환한다."""

from datetime import date, datetime, time, timedelta, timezone
import hashlib
import re
from typing import Any, Protocol

from .clock import Clock, utc
from .config import Settings
from .models import CandidateStatus, InterventionCandidate


KST = timezone(timedelta(hours=9))
_INCOMPLETE = re.compile(r"미완료|못\s*했|못\s*끝|못\s*완성|완성하지\s*못|안\s*했|해야\s*(?:해|한|함|할)|마감")
_COMPLETED = re.compile(r"(?<!미)완료(?:했(?:어|다|음|습니다|어요)|됨)?$|끝냈(?:어|다|음|습니다|어요)$|다\s*했(?:어|다)$")
_NONACTIONABLE_TYPES = {"preference", "identity", "relationship", "routine", "knowledge",
                        "learning_preference", "recipe", "recent_meal", "recent_cooking_event"}
_RELATIVE = re.compile(r"오늘|내일|모레")
_TIME = re.compile(r"(?:(오전|오후)\s*)?(\d{1,2})\s*시(?:\s*(\d{1,2})\s*분)?")


def memory_terminal_state(fact: dict[str, Any]) -> CandidateStatus | None:
    """완료 상태 또는 명확한 완료 진술만 인정한다. 완료 질문/부정은 확정하지 않는다."""
    if fact.get("status") == "completed":
        return CandidateStatus.COMPLETED
    if fact.get("status") == "cancelled":
        return CandidateStatus.CANCELLED
    if fact.get("status") == "expired":
        return CandidateStatus.EXPIRED
    content = fact.get("content")
    if not isinstance(content, str) or re.search(r"여부|는지|했나|했니|했냐|[?？]|아직|미완료|못|않|안\s*(?:했|끝|완)|착각|했어야", content):
        return None
    statement = content.strip().rstrip(".!。！")
    if re.search(r"취소했(?:어|다)$|취소됨$", statement):
        return CandidateStatus.CANCELLED
    return CandidateStatus.COMPLETED if _COMPLETED.search(statement) else None


class MemoryAdapter(Protocol):
    def retrieve(self) -> list[dict[str, Any]]: ...

    def mark_completed(self, memory_id: str, response: str) -> bool: ...


class MockMemoryAdapter:
    """네트워크/LLM 없이 장기기억 조회와 완료 갱신을 재현한다."""

    def __init__(self, facts: list[dict[str, Any]]) -> None:
        self.facts = [dict(fact) for fact in facts]

    def retrieve(self) -> list[dict[str, Any]]:
        return [dict(fact) for fact in self.facts]

    def mark_completed(self, memory_id: str, response: str) -> bool:
        for fact in self.facts:
            if str(fact.get("memory_id")) == memory_id:
                fact["status"] = "completed"
                return True
        return False


class RemoteMemoryAdapter:
    """실제로 존재하는 MindMate 헬퍼만 호출한다. helper는 테스트에서 교체 가능.

    직접 완료 수정 API가 없으므로 기존 create_memory_note로 완료 사실을 저장한다.
    원래 fact의 상태 변경 성공을 의미하지 않는다. 로컬 Queue가 반복 알림을 차단한다.
    search_query를 지정할 때만 검색 API를 추가 호출한다.
    """

    def __init__(self, user_id: str, helper: Any, *, limit: int = 100,
                 search_query: str | None = None) -> None:
        if not user_id.strip() or limit < 1:
            raise ValueError("사용자 ID와 양수 검색 개수가 필요합니다.")
        self.user_id, self.helper, self.limit = user_id, helper, limit
        self.search_query = search_query

    @classmethod
    def from_mindmate(cls, user_id: str, **kwargs: Any) -> "RemoteMemoryAdapter":
        """명시적으로 요청한 경우에만 기존 설정을 불러온다. import 자체는 API를 호출하지 않는다."""
        if __package__.startswith("mindmate."):
            from ..db import remote_memory_helper
        else:
            from db import remote_memory_helper
        return cls(user_id, remote_memory_helper, **kwargs)

    def retrieve(self) -> list[dict[str, Any]]:
        facts = self.helper.list_memory_facts(self.user_id, include_expired=False, limit=self.limit)
        if self.search_query:
            facts = facts + self.helper.search_memory_facts(
                self.user_id, self.search_query, k=self.limit, pool=self.limit)
        return list({str(fact["memory_id"]): fact for fact in facts if fact.get("memory_id") is not None}.values())

    def mark_completed(self, memory_id: str, response: str) -> bool:
        self.helper.create_memory_note(self.user_id, f"기억 ID {memory_id} 관련 작업 완료 확인. 사용자 응답: {response}")
        return True


def _datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return utc(value)
    if isinstance(value, str) and "T" in value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return utc(parsed)
    return None


class MemoryTriggerDetector:
    """기억에서 WHAT/WHY를 추출한다. 센서 입력은 받지 않는다."""

    def __init__(self, settings: Settings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock

    def detect(self, facts: list[dict[str, Any]]) -> list[InterventionCandidate]:
        """잘못된 기억 한 건은 건너뛰고 나머지 후보는 유지한다."""
        candidates = []
        for fact in facts:
            try:
                candidate = self._candidate(fact, utc(self.clock.now()))
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
            if candidate is not None:
                candidates.append(candidate)
        return candidates

    def _candidate(self, fact: dict[str, Any], now: datetime) -> InterventionCandidate | None:
        if not isinstance(fact, dict):
            return None
        content = fact.get("content")
        if fact.get("memory_id") is None or not isinstance(content, str) or not content.strip():
            return None
        if (fact.get("scope") == "blocked" or fact.get("selection_status") in {"archived", "blocked"}
                or fact.get("validity_status") in {"outdated", "uncertain"}
                or memory_terminal_state(fact) is not None):
            return None
        confidence = fact.get("confidence")
        if confidence is not None and (not 0 <= float(confidence) <= 1 or float(confidence) < self.settings.min_confidence):
            return None
        kind = str(fact.get("memory_type", "")).lower()
        if kind in _NONACTIONABLE_TYPES:
            return None
        if kind not in {"task", "event", "schedule", "follow_up", "followup"} and not _INCOMPLETE.search(content):
            return None
        reference = _datetime(fact.get("created_at"))
        deadline = self._deadline(fact, content, reference)
        # 일정은 날짜가 있어야 하고, 기한 없는 task는 명확한 미완료 근거가 있어야 한다.
        if deadline is None and (kind in {"event", "schedule"} or
                                 (kind not in {"follow_up", "followup"} and not _INCOMPLETE.search(content))):
            return None
        if _RELATIVE.search(content) and reference is None and not fact.get("event_time"):
            return None
        expires_at = deadline or now + timedelta(seconds=self.settings.undated_task_lifetime_seconds)
        valid_until = fact.get("valid_until")
        if valid_until:
            validity = _datetime(valid_until)
            if validity is None:
                validity = datetime.combine(date.fromisoformat(str(valid_until)), time(), KST).astimezone(timezone.utc)
            expires_at = min(expires_at, validity)
        if expires_at <= now:
            return None
        eligible_at = now if deadline is None else deadline - timedelta(seconds=self.settings.reminder_lead_seconds)
        if expires_at <= eligible_at:
            return None
        priority = int(fact.get("importance") or 3)
        if not 1 <= priority <= 5:
            return None
        memory_id = str(fact["memory_id"])
        key = self._dedup_key(content, deadline)
        candidate_id = hashlib.sha256(f"{memory_id}|{key}".encode()).hexdigest()[:32]
        message = f"{content.strip()} — 완료 여부를 확인해 주실래요?" if kind == "task" or _INCOMPLETE.search(content) else f"알림: {content.strip()}"
        reason = f"장기기억 {memory_id}: {content.strip()}"
        if deadline:
            reason += f" (기한 {deadline.astimezone(KST).isoformat()})"
        return InterventionCandidate(candidate_id, memory_id, message, reason, priority,
                                     now, eligible_at, expires_at, key,
                                     deadline_at=deadline.isoformat() if deadline else None)

    @staticmethod
    def _dedup_key(content: str, deadline: datetime | None) -> str:
        normalized = " ".join(content.lower().split())
        return hashlib.sha256(f"{normalized}|{deadline.isoformat() if deadline else 'undated'}".encode()).hexdigest()

    def identity_key(self, fact: dict[str, Any]) -> str | None:
        """중복 출처의 완료를 연결하기 위한 식별값. 후보 생성 권한을 부여하지 않는다."""
        try:
            content = fact.get("content")
            if not isinstance(content, str) or not content.strip():
                return None
            deadline = self._deadline(fact, content, _datetime(fact.get("created_at")))
            return self._dedup_key(content, deadline)
        except (ValueError, TypeError, OverflowError):
            return None

    def _deadline(self, fact: dict[str, Any], content: str, reference: datetime | None) -> datetime | None:
        value = fact.get("event_time")
        exact = _datetime(value)
        if exact is not None:
            return exact
        target: date | None = None
        if value:
            target = date.fromisoformat(str(value))
        else:
            match = re.search(r"\d{4}-\d{2}-\d{2}", content)
            if match:
                target = date.fromisoformat(match.group())
            else:
                relative = _RELATIVE.search(content)
                if relative and reference:
                    days = {"오늘": 0, "내일": 1, "모레": 2}[relative.group()]
                    target = reference.astimezone(KST).date() + timedelta(days=days)
        if target is None:
            return None
        clock_match = _TIME.search(content)
        if clock_match:
            period, hour_text, minute_text = clock_match.groups()
            hour, minute = int(hour_text), int(minute_text or 0)
            if period:
                if not 1 <= hour <= 12:
                    raise ValueError("오전/오후 시간 형식 오류")
                hour = hour % 12 + (12 if period == "오후" else 0)
            return datetime.combine(target, time(hour, minute), KST).astimezone(timezone.utc)
        # 날짜만 알려진 일정은 해당 날짜가 끝날 때 만료된다.
        return datetime.combine(target + timedelta(days=1), time(), KST).astimezone(timezone.utc)
