"""기존 SQLite 기술을 재사용한 후보 Queue와 판단 데이터 저장소."""

from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any, Iterator
import weakref

from .clock import utc
from .models import CandidateStatus, DeliveryStatus, InterventionCandidate, jsonable


class SQLiteStore:
    """동일 연결의 접근을 직렬화하고 모든 변경을 transaction으로 저장한다."""

    _owner_lock = threading.RLock()
    _owners = weakref.WeakValueDictionary()

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.lock = threading.RLock()
        self.closed = False
        self.identity = str(Path(path).resolve()).casefold() if str(path) != ":memory:" else f"memory:{id(self)}"
        self.connection = sqlite3.connect(str(path), check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        with self.connection:
            self.connection.executescript("""
                CREATE TABLE IF NOT EXISTS candidates (
                    candidate_id TEXT PRIMARY KEY, dedup_key TEXT UNIQUE NOT NULL,
                    source_memory_id TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
                    priority INTEGER NOT NULL, eligible_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                    delivery_status TEXT NOT NULL DEFAULT 'NOT_ATTEMPTED', attempted_at TEXT,
                    memory_sync_status TEXT NOT NULL DEFAULT 'NOT_REQUESTED', completion_response TEXT
                );
                CREATE INDEX IF NOT EXISTS candidates_ready ON candidates(status, eligible_at);
                CREATE TABLE IF NOT EXISTS candidate_sources (
                    candidate_id TEXT NOT NULL, memory_id TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY(candidate_id, memory_id)
                );
                CREATE INDEX IF NOT EXISTS sources_memory ON candidate_sources(memory_id);
                CREATE TABLE IF NOT EXISTS decisions (
                    decision_id TEXT PRIMARY KEY, candidate_id TEXT, timestamp TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS decisions_candidate ON decisions(candidate_id, timestamp);
                CREATE TABLE IF NOT EXISTS permission_probes (
                    probe_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL, state TEXT NOT NULL,
                    created_at TEXT NOT NULL, deadline TEXT, notification_id TEXT,
                    response_id TEXT UNIQUE
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_probe ON permission_probes((1))
                WHERE state IN ('REQUESTED','AWAITING_RESPONSE','GRANTED','NOTIFICATION_PENDING','UNRESOLVED');
                CREATE TABLE IF NOT EXISTS permission_response_events (
                    response_id TEXT PRIMARY KEY, probe_id TEXT NOT NULL, timestamp TEXT NOT NULL
                );
            """)
            # 직접 출력 이력 조회(hold_reason)가 반복 WAIT 행 전체를 JSON 파싱하지 않게 한다.
            # 기존 DB에도 IF NOT EXISTS로 추가되며 테이블/payload 형식은 그대로다.
            self.connection.execute("""CREATE INDEX IF NOT EXISTS decisions_output_kind
                ON decisions(json_extract(payload,'$.output_kind'), timestamp)""")
            columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(candidates)")}
            if "deferred_until" not in columns:
                self.connection.execute("ALTER TABLE candidates ADD COLUMN deferred_until TEXT")
            self.connection.execute("""INSERT OR IGNORE INTO permission_response_events
                SELECT response_id,probe_id,created_at FROM permission_probes WHERE response_id IS NOT NULL""")
            # 기존 V1 DB도 대표 출처를 잃지 않고 새 출처 연결 방식으로 복구한다.
            self.connection.execute("""INSERT OR IGNORE INTO candidate_sources(candidate_id,memory_id)
                SELECT candidate_id,source_memory_id FROM candidates""")

    def close(self) -> None:
        """저장소 연결을 종료한다. 이미 닫힌 연결에 호출해도 안전하다."""
        with self.lock:
            self.connection.close()
            self.closed = True

    def register_agent(self, agent: Any) -> bool:
        """같은 프로세스의 살아 있는 Agent를 재시작으로 오해하지 않는다. 반환값은 복구 필요 여부다."""
        with self._owner_lock:
            owners = self._owners.get(self.identity)
            if owners is None:
                owners = weakref.WeakSet()
                self._owners[self.identity] = owners
            first_live_agent = not any(not owner.store.closed for owner in owners)
            owners.add(agent)
            self._owner_group = owners
            return first_live_agent

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """읽기-검사-쓰기를 함께 잠근다. 중첩 호출은 바깥 transaction에 참여하며 중간 commit하지 않는다."""
        with self.lock:
            outer = self.connection.in_transaction
            if not outer:
                self.connection.execute("BEGIN IMMEDIATE")
            try:
                yield
                if not outer:
                    self.connection.commit()
            except BaseException:
                if not outer:
                    self.connection.rollback()
                raise


class InterventionQueue:
    """WAIT 후보를 보존해 재평가하고 종료 상태와 전송 중인 후보를 다시 등록하지 않는다."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def add(self, candidate: InterventionCandidate) -> bool:
        """같은 ID 또는 같은 내용/기한의 후보는 완료 이후에도 중복 등록하지 않는다."""
        if candidate.status != CandidateStatus.PENDING or candidate.expires_at <= candidate.eligible_at:
            raise ValueError("후보의 상태 또는 시간 범위가 올바르지 않습니다.")
        payload = json.dumps(jsonable(candidate), ensure_ascii=False)
        with self.store.transaction():
            cursor = self.store.connection.execute("""
                INSERT OR IGNORE INTO candidates
                (candidate_id,dedup_key,source_memory_id,payload,status,priority,eligible_at,expires_at)
                VALUES (?,?,?,?,?,?,?,?)
            """, (candidate.candidate_id, candidate.dedup_key, candidate.source_memory_id, payload,
                  candidate.status.value, candidate.priority, utc(candidate.eligible_at).isoformat(),
                  utc(candidate.expires_at).isoformat()))
            inserted = cursor.rowcount == 1
            if not inserted:
                row = self.store.connection.execute("SELECT * FROM candidates WHERE dedup_key=?", (candidate.dedup_key,)).fetchone()
                assert row is not None
                data = json.loads(row["payload"])
                # 검색할 때마다 기한 없는 작업의 수명을 연장하지 않고 새 보존 만료는 즉시 반영한다.
                expires_at = min(datetime.fromisoformat(row["expires_at"]), utc(candidate.expires_at))
                eligible_at = min(datetime.fromisoformat(row["eligible_at"]), utc(candidate.eligible_at))
                priority = max(row["priority"], candidate.priority)
                if candidate.source_memory_id.startswith('future-task:'):
                    priority = candidate.priority
                    # Task 문장은 조회 날짜 기준(오늘/내일)이므로 최신 조회 문장으로 바꾼다. 식별 키는 같다.
                    data.update(intervention_content=candidate.intervention_content)
                data.update(expires_at=expires_at.isoformat(), eligible_at=eligible_at.isoformat(), priority=priority)
                # 기존 DB 후보도 새 메모리 조회의 기한/맥락 메타데이터를 반영한다.
                data.update(context_kind=candidate.context_kind, deadline_at=candidate.deadline_at)
                self.store.connection.execute("""UPDATE candidates SET payload=?, expires_at=?, eligible_at=?, priority=?
                    WHERE candidate_id=?""", (json.dumps(data, ensure_ascii=False), expires_at.isoformat(),
                                              eligible_at.isoformat(), priority, row["candidate_id"]))
            self._link_source(candidate.source_memory_id, candidate.dedup_key)
            return inserted

    def _link_source(self, memory_id: str, dedup_key: str) -> None:
        """같은 작업을 가리키는 기억 ID를 대표 후보에 연결한다. 완료 출처도 연결 가능하다."""
        # add/reconcile_source의 transaction 내부에서도 호출하므로 여기서는 commit하지 않는다.
        row = self.store.connection.execute("SELECT candidate_id FROM candidates WHERE dedup_key=?", (dedup_key,)).fetchone()
        if row:
            self.store.connection.execute("""INSERT INTO candidate_sources(candidate_id,memory_id,active) VALUES (?,?,1)
                ON CONFLICT(candidate_id,memory_id) DO UPDATE SET active=1""", (row["candidate_id"], memory_id))

    def reconcile_source(self, memory_id: str, active_key: str | None, identity_key: str | None,
                         terminal: CandidateStatus | None) -> None:
        """조회된 출처가 무효/교체되면 옛 후보를 억제한다. 목록에 없는 기억은 추측하지 않는다."""
        with self.store.transaction():
            if identity_key:
                self._link_source(memory_id, identity_key)
            if terminal:
                self.reconcile(memory_id, terminal)
            self.store.connection.execute("UPDATE candidate_sources SET active=0 WHERE memory_id=?", (memory_id,))
            if active_key:
                self._link_source(memory_id, active_key)

    def _candidate(self, row: sqlite3.Row) -> InterventionCandidate:
        data = json.loads(row["payload"])
        for name in ("created_at", "eligible_at", "expires_at"):
            data[name] = datetime.fromisoformat(data[name])
        data["status"] = CandidateStatus(row["status"])
        # 대표 출처가 다른 작업으로 바뀌면 현재 유효한 동일 작업 출처를 사용한다.
        sources = self.store.connection.execute("""SELECT memory_id FROM candidate_sources
            WHERE candidate_id=? AND active=1 ORDER BY memory_id""", (row["candidate_id"],)).fetchall()
        ids = [source["memory_id"] for source in sources]
        source_id = row["source_memory_id"] if row["source_memory_id"] in ids or not ids else ids[0]
        old_source = data["source_memory_id"]
        data["source_memory_id"] = source_id
        data["reason"] = data["reason"].replace(f"장기기억 {old_source}:", f"장기기억 {source_id}:", 1)
        return InterventionCandidate(**data)

    def get(self, candidate_id: str) -> InterventionCandidate | None:
        with self.store.lock:
            row = self.store.connection.execute("SELECT * FROM candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
            return self._candidate(row) if row else None

    def ready(self, now: datetime, *, retry_seconds: float = 30.0) -> list[InterventionCandidate]:
        """기한이 지난 후보를 먼저 만료시키고 우선순위/빠른 마감 순서로 선택한다."""
        now_text = utc(now).isoformat()
        retry_before = (utc(now) - timedelta(seconds=retry_seconds)).isoformat()
        with self.store.transaction():
            self.store.connection.execute("""UPDATE candidates SET status='EXPIRED'
                WHERE status='PENDING' AND expires_at<=?""", (now_text,))
            rows = self.store.connection.execute("""SELECT * FROM candidates
                WHERE status='PENDING' AND eligible_at<=? AND expires_at>?
                AND (deferred_until IS NULL OR deferred_until<=?)
                AND EXISTS (SELECT 1 FROM candidate_sources s WHERE s.candidate_id=candidates.candidate_id AND s.active=1)
                AND (delivery_status='NOT_ATTEMPTED' OR
                     (delivery_status='FAILED' AND attempted_at<=?))
                ORDER BY priority DESC, expires_at ASC, candidate_id ASC""", (now_text, now_text, now_text, retry_before)).fetchall()
            return [self._candidate(row) for row in rows]

    def set_status(self, candidate_id: str, status: CandidateStatus) -> bool:
        """허용된 상태 전환만 저장한다. 이미 종료된 후보를 되살리지 않는다."""
        allowed = {
            CandidateStatus.DELIVERED: ("PENDING",),
            CandidateStatus.COMPLETED: ("PENDING", "DELIVERED"),
            CandidateStatus.CANCELLED: ("PENDING", "DELIVERED"),
            CandidateStatus.EXPIRED: ("PENDING",),
        }
        if status not in allowed:
            raise ValueError("PENDING으로 되돌릴 수 없습니다.")
        placeholders = ",".join("?" for _ in allowed[status])
        with self.store.transaction():
            cursor = self.store.connection.execute(
                f"UPDATE candidates SET status=? WHERE candidate_id=? AND status IN ({placeholders})",
                (status.value, candidate_id, *allowed[status]))
            return cursor.rowcount == 1

    def pending(self, now: datetime) -> list[InterventionCandidate]:
        """시작 전/접수 대기/재시도 대기 후보도 WAIT 이유를 설명할 때 반환한다."""
        self.ready(now)
        with self.store.lock:
            rows = self.store.connection.execute("""SELECT * FROM candidates
                WHERE status='PENDING'
                AND EXISTS (SELECT 1 FROM candidate_sources s WHERE s.candidate_id=candidates.candidate_id AND s.active=1)
                ORDER BY priority DESC, expires_at ASC""").fetchall()
            return [self._candidate(row) for row in rows]

    def reconcile(self, memory_id: str, status: CandidateStatus) -> None:
        """기존 기억의 완료/취소/만료를 같은 기억에서 만든 대기 후보에도 반영한다."""
        if status not in {CandidateStatus.COMPLETED, CandidateStatus.CANCELLED, CandidateStatus.EXPIRED}:
            raise ValueError("기억 갱신은 완료, 취소 또는 만료만 지원합니다.")
        with self.store.transaction():
            self.store.connection.execute("""UPDATE candidates SET status=?
                WHERE candidate_id IN (SELECT candidate_id FROM candidate_sources WHERE memory_id=? AND active=1)
                AND status IN ('PENDING','DELIVERED')""", (status.value, memory_id))

    def cooldown_active(self, now: datetime, seconds: float) -> bool:
        with self.store.lock:
            row = self.store.connection.execute("""SELECT MAX(attempted_at) AS last_at FROM candidates
                WHERE delivery_status IN ('SENDING','ACCEPTED','DELIVERED','UNKNOWN')""").fetchone()
            return bool(row["last_at"] and (utc(now) - datetime.fromisoformat(row["last_at"])).total_seconds() < seconds)

    def is_valid(self, candidate_id: str, now: datetime) -> bool:
        """허용을 받은 뒤에도 완료/기억 변경/만료를 다시 확인한다."""
        with self.store.lock:
            return self.store.connection.execute("""SELECT 1 FROM candidates c WHERE candidate_id=?
                AND status='PENDING' AND eligible_at<=? AND expires_at>?
                AND EXISTS (SELECT 1 FROM candidate_sources s WHERE s.candidate_id=c.candidate_id AND s.active=1)""",
                (candidate_id, utc(now).isoformat(), utc(now).isoformat())).fetchone() is not None

    def defer(self, candidate_id: str, until: datetime) -> None:
        """거절/미응답 뒤 같은 후보를 즉시 다시 질문하지 않는다."""
        with self.store.transaction():
            self.store.connection.execute("UPDATE candidates SET deferred_until=? WHERE candidate_id=? AND status='PENDING'",
                                          (utc(until).isoformat(), candidate_id))

    def mark_completion(self, candidate_id: str, response: str) -> bool:
        """로컬 완료와 원격 동기화 대기 상태를 한 번에 저장한다."""
        with self.store.transaction():
            candidate = self.get(candidate_id)
            if candidate is None:
                return False
            # 화면에서 명시적으로 만든 수집 시험 후보는 원격 기억에 존재하지 않는다.
            sync_status = 'NOT_REQUIRED' if candidate.source_memory_id.startswith('collection-trial:') else 'PENDING'
            cursor = self.store.connection.execute("""UPDATE candidates
                SET status='COMPLETED', memory_sync_status=?, completion_response=?, source_memory_id=?
                WHERE candidate_id=? AND status IN ('PENDING','DELIVERED')""", (sync_status, response, candidate.source_memory_id, candidate_id))
            return cursor.rowcount == 1

    def completion_sync_pending(self) -> list[dict[str, Any]]:
        with self.store.lock:
            return [dict(row) for row in self.store.connection.execute("""SELECT candidate_id,source_memory_id,completion_response
                FROM candidates WHERE memory_sync_status IN ('PENDING','FAILED')""").fetchall()]

    def mark_memory_sync(self, candidate_id: str, success: bool) -> None:
        with self.store.transaction():
            self.store.connection.execute("UPDATE candidates SET memory_sync_status=? WHERE candidate_id=?",
                                          ("SYNCED" if success else "FAILED", candidate_id))


class DecisionLogger:
    """예측, 최종 행동, 전달 결과와 사용자 정답을 서로 다른 필드로 보관한다."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

    def _insert(self, record: dict[str, Any]) -> None:
        self.store.connection.execute("INSERT INTO decisions(decision_id,candidate_id,timestamp,payload) VALUES (?,?,?,?)",
                                      (record["decision_id"], record["candidate_id"], record["timestamp"],
                                       json.dumps(record, ensure_ascii=False, allow_nan=False)))

    def log(self, record: dict[str, Any]) -> None:
        with self.store.transaction():
            self._insert(record)

    def get(self, decision_id: str) -> dict[str, Any]:
        with self.store.lock:
            row = self.store.connection.execute("SELECT payload FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
            if row is None:
                raise ValueError("판단 ID를 찾을 수 없습니다.")
            return json.loads(row["payload"])

    def _update(self, record: dict[str, Any]) -> None:
        self.store.connection.execute("UPDATE decisions SET payload=? WHERE decision_id=?",
                                      (json.dumps(record, ensure_ascii=False, allow_nan=False), record["decision_id"]))

    def finish_delivery(self, decision_id: str, status: DeliveryStatus, *, detail: str = "", at: datetime | None = None) -> None:
        """전달 ACK는 실제 출력 시도 행에만 반영한다. 실패 ACK 뒤 재시도는 별도 판단이다."""
        if status not in {DeliveryStatus.ACCEPTED, DeliveryStatus.DELIVERED, DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN}:
            raise ValueError("출력 결과 상태가 올바르지 않습니다.")
        with self.store.transaction():
            record = self.get(decision_id)
            if record["final_decision"] not in {"ASK_PERMISSION", "INTERVENE"} or not record["delivery_attempted"]:
                raise ValueError("실제 출력 요청이 없는 판단에는 전달 ACK를 붙일 수 없습니다.")
            current = record["delivery_status"]
            if current in {"DELIVERED", "FAILED"}:
                if current == status.value or status in {DeliveryStatus.ACCEPTED, DeliveryStatus.UNKNOWN}:
                    return
                raise ValueError("확정된 전달 결과를 뒤집을 수 없습니다.")
            record["delivery_status"] = status.value
            permission = record.get("output_kind") == "PERMISSION"
            record["intervention_executed"] = not permission and status == DeliveryStatus.DELIVERED
            record["probe_executed"] = permission and status == DeliveryStatus.DELIVERED
            record["output_submitted"] = status in {DeliveryStatus.ACCEPTED, DeliveryStatus.DELIVERED}
            record["delivery_detail"] = detail
            if status == DeliveryStatus.DELIVERED:
                record["delivered_at"] = utc(at).isoformat() if at else record["timestamp"]
            self._update(record)
            if permission or record.get('output_kind') == 'DIALOGUE':
                return
            self.store.connection.execute("UPDATE candidates SET delivery_status=? WHERE candidate_id=?",
                                          (status.value, record["candidate_id"]))
            if status == DeliveryStatus.DELIVERED:
                self.store.connection.execute("UPDATE candidates SET status='DELIVERED' WHERE candidate_id=? AND status='PENDING'",
                                              (record["candidate_id"],))

    def recover_interrupted(self) -> None:
        """출력 중 재시작하면 전달 불명 상태로 보존하고 자동으로 재전송하지 않는다."""
        with self.store.transaction():
            # 전체 이력을 매 시작마다 파싱하지 않는다. SENDING 행만 고른 뒤 아래에서 다시 확인한다.
            rows = self.store.connection.execute("""SELECT payload FROM decisions
                WHERE json_extract(payload,'$.delivery_status')='SENDING'""").fetchall()
            for row in rows:
                record = json.loads(row["payload"])
                if record["delivery_status"] == "SENDING":
                    record["delivery_status"] = "UNKNOWN"
                    record["delivery_detail"] = "출력 처리 중 종료되어 실제 전달 여부를 확인할 수 없습니다."
                    self._update(record)
            self.store.connection.execute("UPDATE candidates SET delivery_status='UNKNOWN' WHERE delivery_status='SENDING'")

    def record_feedback(self, decision_id: str, feedback: str, *, timing_label: str | None = None,
                        helpfulness_label: str | None = None, label_source: str = "USER",
                        question_timing_label: str | None = None, notification_timing_label: str | None = None,
                        rated_at: datetime | None = None) -> None:
        """수신자가 실제 평가한 경우에만 정답을 저장한다. 모델 예측은 복사하지 않는다."""
        if any(value not in {None, "YES", "NO"} for value in (timing_label, helpfulness_label, question_timing_label, notification_timing_label)):
            raise ValueError("레이블은 YES/NO/None만 허용합니다.")
        if label_source not in {"USER", "CONTROLLED_EXPERIMENT"} or not feedback.strip():
            raise ValueError("평가 내용과 실제 평가 출처가 필요합니다.")
        with self.store.transaction():
            record = self.get(decision_id)
            if record["delivery_status"] != "DELIVERED":
                raise ValueError("실제 전달이 확인된 판단만 사용자 개입 평가를 받을 수 있습니다.")
            if record.get('output_kind') not in ('PERMISSION', 'NOTIFICATION'):
                raise ValueError('질문 또는 알림 출력만 평가할 수 있습니다.')
            permission = record.get('output_kind') == 'PERMISSION'
            if permission and (notification_timing_label is not None or helpfulness_label is not None):
                raise ValueError('질문 기록에는 질문 타이밍만 평가할 수 있습니다.')
            if not permission and question_timing_label is not None:
                raise ValueError('알림 기록에는 알림 타이밍/도움 여부를 평가하세요.')
            target = 'question_timing_label' if permission else 'notification_timing_label'
            updates = {'question_timing_label': question_timing_label, 'notification_timing_label': notification_timing_label,
                       'helpfulness_label': helpfulness_label}
            if timing_label is not None:
                if updates[target] not in (None, timing_label):
                    raise ValueError('서로 다른 타이밍 레이블을 동시에 지정할 수 없습니다.')
                updates[target] = timing_label
            at = utc(rated_at or datetime.now(timezone.utc)).isoformat()
            if at < record.get('delivered_at', record['timestamp']):
                raise ValueError('평가 시각은 실제 전달 이후여야 합니다.')
            for field, value in updates.items():
                if value is not None:
                    record[field] = value
                    record[field + '_source'] = label_source
                    record[field + '_rated_at'] = at
            if updates[target] is not None:
                record.update(timing_label=updates[target], feedback_label=updates[target])
            record.update(user_feedback=feedback, label_source=label_source, feedback_rated_at=at)
            self._update(record)

    def export_training_data(self, path: str | Path | None = None, *, target: str = "permission",
                             labelled_only: bool = True) -> list[dict[str, Any]]:
        """허용/시점/유용성 데이터셋을 분리한다. 예측을 label로 복사하지 않는다."""
        if target not in {"permission", "timing", "question_timing", "notification_timing", "helpfulness", "all"}:
            raise ValueError("target은 permission/timing/helpfulness/all 중 하나여야 합니다.")
        with self.store.lock:
            rows = self.store.connection.execute("SELECT payload FROM decisions ORDER BY timestamp, decision_id").fetchall()
            records = [json.loads(row["payload"]) for row in rows]
        if target != "all":
            kind = "PERMISSION" if target in ("permission", "question_timing") else "NOTIFICATION"
            records = [record for record in records if record.get("output_kind", "NOTIFICATION") == kind]
        for record in records:
            field = "permission_label" if target == "permission" else "timing_label" if target == "timing" else target + "_label"
            record["label"] = record.get(field) if target != "all" else None
            record["label_target"] = target
            if target not in ("all", "permission"):
                record["label_source"] = record.get(field + "_source", record.get("label_source"))
                record["rated_at"] = record.get(field + "_rated_at", record.get("feedback_rated_at"))
            if target == "permission":
                record["label_source"] = record.get("permission_label_source")
        if labelled_only:
            records = [record for record in records if record["label"] in {"YES", "NO"}]
        if path is not None:
            with Path(path).open("w", encoding="utf-8") as file:
                for record in records:
                    file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        return records

    def metrics(self) -> dict[str, int | float | None]:
        """실제 응답/평가의 분모를 명시한다. 이 수치를 전체 상황의 모델 정확도로 부르지 않는다."""
        records = self.export_training_data(target="all", labelled_only=False)
        probes = [row for row in records if row.get("output_kind") == "PERMISSION" and row["delivery_status"] == "DELIVERED"]
        notifications = [row for row in records if row.get("output_kind") == "NOTIFICATION" and row["delivery_status"] == "DELIVERED"]
        yes = sum(row.get("permission_label") == "YES" for row in probes)
        no = sum(row.get("permission_label") == "NO" for row in probes)
        timing = [row for row in notifications if row.get("timing_label") in {"YES", "NO"}]
        helpful = [row for row in notifications if row.get("helpfulness_label") in {"YES", "NO"}]
        return {
            "probes_delivered": len(probes), "permission_yes": yes, "permission_no": no,
            "permission_unknown": len(probes) - yes - no,
            "permission_acceptance_rate": yes / (yes + no) if yes + no else None,
            "permission_response_rate": (yes + no) / len(probes) if probes else None,
            "notifications_delivered": len(notifications), "timing_evaluations": len(timing),
            "inappropriate_timing_rate": sum(row["timing_label"] == "NO" for row in timing) / len(timing) if timing else None,
            "helpfulness_evaluations": len(helpful),
            "helpfulness_rate": sum(row["helpfulness_label"] == "YES" for row in helpful) / len(helpful) if helpful else None,
        }
