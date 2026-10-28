"""허용 질문의 수명과 응답 연결을 관리한다. 작업 완료/본 알림 전달과 분리한다."""

from datetime import datetime, timedelta
import re
from typing import Any

from .clock import Clock, utc
from .config import Settings
from .models import DeliveryStatus, PermissionResponse, PermissionState, PredictionValue
from .storage import DecisionLogger, InterventionQueue, SQLiteStore


_YES = {"yes", "y", "네", "예", "응", "응 괜찮아", "네 괜찮아요", "괜찮아", "괜찮아요",
        "지금 괜찮아", "지금 괜찮아요", "말해", "말해도 돼", "좋아", "좋아요", "네 좋아요", "네 네", "네네", "예 예", "응 응",
        "말해주세요", "말해 주세요", "네 말해주세요", "네 말해 주세요", "말해도 돼요", "괜찮습니다"}
_NO = {"no", "n", "아니", "아니요", "아니야", "지금 바빠", "지금은 바빠", "지금은 안 돼",
       "지금은 안돼", "나중에", "나중에 말해", "지금 말하지 마"}
_CONTENT_REJECTION = {"그 알림은 필요 없어", "그 알림 필요 없어", "그건 필요 없어"}


class PermissionManager:
    """질문은 한 사용자 DB에서 하나만 진행한다. SQLite 예약으로 동시 질문을 막는다."""

    def __init__(self, store: SQLiteStore, clock: Clock, settings: Settings) -> None:
        self.store, self.clock, self.settings = store, clock, settings
        self.queue, self.logger = InterventionQueue(store), DecisionLogger(store)

    def active(self) -> dict[str, Any] | None:
        with self.store.lock:
            row = self.store.connection.execute("""SELECT * FROM permission_probes
                WHERE state IN ('REQUESTED','AWAITING_RESPONSE','GRANTED','NOTIFICATION_PENDING','UNRESOLVED')""").fetchone()
            return dict(row) if row else None

    def cooldown_active(self) -> bool:
        now = utc(self.clock.now())
        cooldown = self._collection_interval(self.settings.cooldown_seconds)
        with self.store.lock:
            row = self.store.connection.execute("SELECT MAX(created_at) AS last_at FROM permission_probes WHERE state<>'FAILED'").fetchone()
            return (self.queue.cooldown_active(now, cooldown)
                    or bool(row["last_at"] and (now - datetime.fromisoformat(row["last_at"])).total_seconds() < cooldown))

    def _collection_interval(self, default: float) -> float:
        """연구 수집 모드에서만 짧은 간격을 허용한다. 운영 모드의 대기 정책은 보존한다."""
        from .personalization import PolicyRepository
        state = PolicyRepository(self.store).current()
        return state['collection_interval_seconds'] if state['collection'] else default

    def reserve_question(self, candidate_id: str, record: dict[str, Any]) -> bool:
        """질문과 그 직전 Feature/예측을 출력 이전에 원자적으로 저장한다."""
        with self.store.lock:
            self.store.connection.execute("BEGIN IMMEDIATE")
            try:
                now = utc(self.clock.now())
                row = self.store.connection.execute("SELECT deferred_until FROM candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
                if (self.active() or self.cooldown_active() or not self.queue.is_valid(candidate_id, now)
                        or (row and row["deferred_until"] and row["deferred_until"] > now.isoformat())):
                    self.store.connection.rollback()
                    return False
                self.store.connection.execute("""INSERT INTO permission_probes(probe_id,candidate_id,state,created_at)
                    VALUES (?,?,'REQUESTED',?)""", (record["decision_id"], candidate_id, now.isoformat()))
                self.logger._insert(record)
                self.store.connection.commit()
                return True
            except BaseException:
                self.store.connection.rollback()
                raise

    def reserve_notification(self, probe_id: str, record: dict[str, Any]) -> bool:
        """유효한 YES를 한 번만 소비한다. 질문 Cooldown은 본 알림을 지연하지 않는다."""
        with self.store.lock:
            self.store.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.store.connection.execute("SELECT * FROM permission_probes WHERE probe_id=?", (probe_id,)).fetchone()
                now = utc(self.clock.now()).isoformat()
                candidate = self.store.connection.execute("SELECT delivery_status FROM candidates WHERE candidate_id=?", (record["candidate_id"],)).fetchone()
                if (not row or row["state"] != "GRANTED" or not row["deadline"] or row["deadline"] <= now
                        or not self.queue.is_valid(record["candidate_id"], self.clock.now())
                        or not candidate or candidate["delivery_status"] not in {"NOT_ATTEMPTED", "FAILED"}):
                    self.store.connection.rollback()
                    return False
                self.store.connection.execute("UPDATE permission_probes SET state='NOTIFICATION_PENDING',notification_id=? WHERE probe_id=?",
                                              (record["decision_id"], probe_id))
                self.store.connection.execute("UPDATE candidates SET delivery_status='SENDING',attempted_at=? WHERE candidate_id=?",
                                              (now, record["candidate_id"]))
                self.logger._insert(record)
                self.store.connection.commit()
                return True
            except BaseException:
                self.store.connection.rollback()
                raise

    def _state(self, probe_id: str, state: str, *, deadline: datetime | None = None, reason: str = "") -> None:
        state = PermissionState(state).value
        self.store.connection.execute("UPDATE permission_probes SET state=?,deadline=? WHERE probe_id=?",
                                      (state, utc(deadline).isoformat() if deadline else None, probe_id))
        record = self.logger.get(probe_id)
        record.update(permission_state=state, permission_reason=reason)
        self.logger._update(record)

    def on_delivery(self, output_id: str) -> None:
        """실제 질문 전달 후부터 응답 시간을 잰다. 중복 ACK는 deadline을 연장하지 않는다."""
        with self.store.transaction():
            record = self.logger.get(output_id)
            probe_id = record.get("probe_id")
            row = self.store.connection.execute("SELECT * FROM permission_probes WHERE probe_id=?", (probe_id,)).fetchone()
            if not row:
                return
            status, now = record["delivery_status"], utc(self.clock.now())
            if record["output_kind"] == "PERMISSION":
                if row["state"] not in {"REQUESTED", "UNRESOLVED"} or row["notification_id"]:
                    return
                if status == "DELIVERED":
                    deadline = now + timedelta(seconds=self.settings.permission_timeout_seconds)
                    record.update(permission_response_deadline=deadline.isoformat(), transcription_pending=False)
                    self.logger._update(record)
                    self._state(probe_id, "AWAITING_RESPONSE", deadline=deadline)
                elif status == "FAILED":
                    self._state(probe_id, "FAILED", reason="QUESTION_NOT_DELIVERED")
                    self.queue.defer(row["candidate_id"], now + timedelta(seconds=self.settings.retry_seconds))
                elif status == "UNKNOWN":
                    self._state(probe_id, "UNRESOLVED", reason="QUESTION_DELIVERY_UNKNOWN")
            elif row["notification_id"] == output_id:
                if status == "DELIVERED":
                    self._state(probe_id, "CONSUMED")
                elif status == "FAILED":
                    self._state(probe_id, "FAILED", reason="NOTIFICATION_NOT_DELIVERED")
                    self.queue.defer(row["candidate_id"], now + timedelta(seconds=self.settings.unanswered_retry_seconds))
                elif status == "UNKNOWN":
                    self._state(probe_id, "UNRESOLVED", reason="NOTIFICATION_DELIVERY_UNKNOWN")

    def expire(self) -> None:
        """미응답/허용 만료를 null 레이블로 처리한다. 출력 불명은 자동 재전송하지 않는다."""
        with self.store.transaction():
            active = self.active()
            if not active:
                return
            now = utc(self.clock.now())
            if not self.queue.is_valid(active["candidate_id"], now):
                self._state(active["probe_id"], "CANCELLED", reason="CANDIDATE_INVALID")
                return
            if active["state"] in {"AWAITING_RESPONSE", "GRANTED"} and active["deadline"] <= now.isoformat():
                self._state(active["probe_id"], "TIMED_OUT", reason="RESPONSE_TIMEOUT" if active["state"] == "AWAITING_RESPONSE" else "GRANT_EXPIRED")
                self.queue.defer(active["candidate_id"], now + timedelta(seconds=self._collection_interval(self.settings.unanswered_retry_seconds)))
            elif active["state"] in {"REQUESTED", "NOTIFICATION_PENDING"}:
                output_id = active["notification_id"] or active["probe_id"]
                record = self.logger.get(output_id)
                if (now - datetime.fromisoformat(record["timestamp"])).total_seconds() >= self.settings.output_ack_timeout_seconds:
                    self.logger.finish_delivery(output_id, DeliveryStatus.UNKNOWN, at=now)
                    self.on_delivery(output_id)

    def recover(self) -> None:
        """재시작 이전의 YES는 재사용하지 않는다. 전송 중 종료는 불명 상태로 보존한다."""
        with self.store.transaction():
            active = self.active()
            if not active:
                return
            now = utc(self.clock.now())
            if active["state"] in {"REQUESTED", "NOTIFICATION_PENDING", "UNRESOLVED"}:
                output_id = active["notification_id"] or active["probe_id"]
                record = self.logger.get(output_id)
                if record["delivery_status"] in {"SENDING", "ACCEPTED", "UNKNOWN"}:
                    self.logger.finish_delivery(output_id, DeliveryStatus.UNKNOWN, at=now)
                    self._state(active["probe_id"], "UNRESOLVED", reason="PROCESS_RESTART")
                    return
            self._state(active["probe_id"], "CANCELLED", reason="PROCESS_RESTART")
            self.queue.defer(active["candidate_id"], now + timedelta(seconds=self._collection_interval(self.settings.unanswered_retry_seconds)))

    def begin_response(self, probe_id: str, response_id: str, started_at: datetime) -> bool:
        """답변을 제때 시작하면 전사 지연만 한정적으로 기다린다. 말하기 시작 기한은 연장하지 않는다."""
        with self.store.transaction():
            self.expire()
            row = self.store.connection.execute('SELECT * FROM permission_probes WHERE probe_id=?', (probe_id,)).fetchone()
            if not row or row['state'] != 'AWAITING_RESPONSE':
                return False
            record = self.logger.get(probe_id)
            deadline = datetime.fromisoformat(record.get('permission_response_deadline') or row['deadline'])
            delivered = datetime.fromisoformat(record['delivered_at'])
            at, now = utc(started_at), utc(self.clock.now())
            if not delivered <= at < deadline or at > now:
                return False
            extended = deadline + timedelta(seconds=self.settings.transcription_grace_seconds)
            pending = list(record.get('transcription_items') or [])
            if response_id not in pending:
                pending.append(response_id)
            record.update(permission_response_deadline=deadline.isoformat(), permission_speech_started_at=at.isoformat(),
                          transcription_pending=True, transcription_item_id=response_id, transcription_items=pending[-32:],
                          transcription_failed=False)
            self.logger._update(record)
            self.store.connection.execute('UPDATE permission_probes SET deadline=? WHERE probe_id=?', (extended.isoformat(), probe_id))
            return True

    def transcription_failed(self, probe_id: str, response_id: str) -> None:
        """인식 실패는 사용자 NO가 아니다. 화면에 실패를 남기고 원래 답변 기한으로 복귀한다."""
        with self.store.transaction():
            record = self.logger.get(probe_id)
            pending = list(record.get('transcription_items') or [])
            if response_id not in pending or record.get('permission_state') != 'AWAITING_RESPONSE':
                return
            pending.remove(response_id)
            record.update(transcription_pending=bool(pending), transcription_items=pending, transcription_failed=True)
            self.logger._update(record)
            if not pending:
                self.store.connection.execute("UPDATE permission_probes SET deadline=? WHERE probe_id=? AND state='AWAITING_RESPONSE'",
                                              (record['permission_response_deadline'], probe_id))

    def respond(self, probe_id: str, response: str, *, response_id: str | None = None,
                responded_at: datetime | None = None, response_method: str = 'TEXT') -> PermissionResponse:
        """해당 질문이 실제 전달됐고 응답 시간이 유효할 때만 YES/NO를 붙인다."""
        # 전사의 쉼표/반복 단답 때문에 명확한 허용이 누락되지 않게 한다.
        # 물음표와 긴 문장은 보존해 '네?'나 '네, 하지만 안 돼요'를 YES로 추측하지 않는다.
        normalized = " ".join(re.sub('[,，、]', ' ', response.strip().rstrip(".!。！").lower()).split())
        if response_id is not None and (not isinstance(response_id, str) or not response_id.strip()):
            raise ValueError("response_id는 비어 있지 않은 문자열이어야 합니다.")
        if response_method not in ('VOICE', 'BUTTON', 'TEXT'):
            raise ValueError('응답 방식은 VOICE/BUTTON/TEXT 중 하나여야 합니다.')
        label = PredictionValue.YES if normalized in _YES else PredictionValue.NO if normalized in _NO else PredictionValue.UNKNOWN
        content_rejected = normalized in _CONTENT_REJECTION
        with self.store.lock:
            self.expire()
            self.store.connection.execute("BEGIN IMMEDIATE")
            try:
                row = self.store.connection.execute("SELECT * FROM permission_probes WHERE probe_id=?", (probe_id,)).fetchone()
                now, response_at = utc(self.clock.now()), utc(responded_at or self.clock.now())
                record = self.logger.get(probe_id) if row else None
                delivered_at = datetime.fromisoformat(record["delivered_at"]) if record and record.get("delivered_at") else None
                duplicate = response_id and self.store.connection.execute("SELECT 1 FROM permission_response_events WHERE response_id=?", (response_id,)).fetchone()
                start_deadline = datetime.fromisoformat(record['permission_response_deadline']) if record and record.get('permission_response_deadline') else None
                if (not row or row["state"] != "AWAITING_RESPONSE" or not delivered_at
                        or not delivered_at <= response_at <= now or duplicate
                        or (start_deadline is not None and response_at >= start_deadline)):
                    self.store.connection.rollback()
                    return PermissionResponse(probe_id, False, PredictionValue.UNKNOWN, "질문 ID/전달 확인/응답 시각이 유효하지 않습니다.")
                if response_id:
                    self.store.connection.execute("INSERT INTO permission_response_events VALUES (?,?,?)", (response_id, probe_id, response_at.isoformat()))
                pending = [item for item in record.get('transcription_items', []) if item != response_id]
                if label != PredictionValue.UNKNOWN or content_rejected:
                    pending = []
                record.update(permission_label=None if label == PredictionValue.UNKNOWN else label.value,
                              permission_response_method=response_method,
                              transcription_pending=bool(pending), transcription_items=pending, transcription_failed=False,
                              permission_response_received_at=now.isoformat(),
                              permission_response_at=response_at.isoformat(),
                              permission_response_text=response if self.settings.record_response_text else None,
                              permission_label_source="USER" if label != PredictionValue.UNKNOWN else None,
                              permission_response_reason="CONTENT_REJECTED" if content_rejected else "DECLINED" if label == PredictionValue.NO else "ACCEPTED" if label == PredictionValue.YES else "AMBIGUOUS")
                self.logger._update(record)
                if label != PredictionValue.UNKNOWN or content_rejected:
                    self.store.connection.execute("UPDATE permission_probes SET response_id=? WHERE probe_id=?", (response_id, probe_id))
                if label == PredictionValue.YES:
                    self._state(probe_id, "GRANTED", deadline=now + timedelta(seconds=self.settings.permission_grant_seconds))
                elif label == PredictionValue.NO:
                    self._state(probe_id, "DENIED")
                    self.store.connection.execute("UPDATE candidates SET deferred_until=? WHERE candidate_id=?",
                                                  ((now + timedelta(seconds=self._collection_interval(self.settings.decline_retry_seconds))).isoformat(), row["candidate_id"]))
                elif content_rejected:
                    self._state(probe_id, "CANCELLED", reason="CONTENT_REJECTED")
                    self.store.connection.execute("UPDATE candidates SET status='CANCELLED' WHERE candidate_id=? AND status='PENDING'", (row["candidate_id"],))
                elif record.get('permission_response_deadline') and not pending:
                    self.store.connection.execute('UPDATE permission_probes SET deadline=? WHERE probe_id=?',
                                                  (record['permission_response_deadline'], probe_id))
                self.store.connection.commit()
                return PermissionResponse(probe_id, True, label, record["permission_response_reason"])
            except BaseException:
                self.store.connection.rollback()
                raise
