"""기억 갱신 주기와 센서 판단 주기를 분리해 전체 V1 파이프라인을 연결한다."""

import asyncio
from datetime import datetime
import threading
from typing import Any, Callable
from uuid import uuid4

from .clock import Clock, utc
from .config import Settings
from .context import ContextManager
from .features import FeatureExtractor
from .memory import MemoryAdapter, MemoryTriggerDetector, memory_terminal_state
from .models import (DecisionAction, DecisionResult, DeliveryReceipt, DeliveryStatus, OutputKind, PermissionResponse, PredictionValue,
                     InterventionCandidate, InterventionMessage, InterruptibilityFeatures, Prediction, SensorSnapshot,
                     jsonable)
from .output import InterventionOutput
from .predictor import InterruptibilityPredictor, RuleBasedPredictor, predict_research_probe, motion_band
from .storage import DecisionLogger, InterventionQueue, SQLiteStore
from .permission import PermissionManager
from .personalization import PolicyRepository
from .calibration import settings_from_dict


class ProactiveAgent:
    """기억 후보 → 센서 판단 → 허용 질문 → YES → 본 알림의 단일 파이프라인.

    동기 호스트에는 tick, async 호스트에는 tick_async를 사용한다. 기존 네트워크
    헬퍼/SQLite가 동기식이므로 tick_async는 전체 작업을 worker thread로 이동한다.
    출력 Adapter도 동기 계약이며 UI thread 전용 출력은 호스트에서 예약해야 한다.
    """

    def __init__(self, memory: MemoryAdapter, output: InterventionOutput, store: SQLiteStore,
                 clock: Clock, settings: Settings | None = None,
                 predictor: InterruptibilityPredictor | None = None,
                 intervention_gate: Callable[[], str | None] | None = None,
                 situation_provider: Callable[[], dict[str, Any]] | None = None) -> None:
        self.memory, self.output, self.store, self.clock = memory, output, store, clock
        self.settings = settings or Settings()
        # 동일 Feature라도 측정 장치/추정 방식이 다를 수 있어 학습용 출처를 별도로 보존한다.
        self.sensor_profile: dict[str, Any] | None = None
        self.queue, self.logger = InterventionQueue(store), DecisionLogger(store)
        self.context = ContextManager(self.settings, clock)
        self.extractor = FeatureExtractor(self.settings, clock)
        self.detector = MemoryTriggerDetector(self.settings, clock)
        self.predictor = predictor or RuleBasedPredictor(self.settings)
        # 선택적 본 앱 gate. 기존 실행 경로는 기본값 None으로 동작을 유지한다.
        self.intervention_gate = intervention_gate
        self.situation_provider = situation_provider
        self.policies = PolicyRepository(store)
        self._decision_settings = self.settings
        self._policy_metadata: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._last_refresh: datetime | None = None
        self.last_memory_error: str | None = None
        # 상시 실행 호스트만 켠다. 같은 WAIT/IGNORE(행동·사유·후보·예측)가 이어지면 DB에 다시 쓰지 않고
        # 직전 기록 ID를 돌려준다. 기존 연구/데모 경로의 tick별 기록은 기본값 False로 유지한다.
        self.dedup_wait_records = False
        self._last_wait: tuple[tuple, str] | None = None
        self.companion = None  # Visual Intent 실사용에서만 주입한다. 기존 경로는 허락 정책을 유지한다.
        self.dialogue = None
        self.permission = PermissionManager(store, clock, self.settings)
        if store.register_agent(self):
            self.logger.recover_interrupted()
            self.permission.recover()

    def ingest(self, snapshot: SensorSnapshot | dict[str, Any]) -> bool:
        """외부 인식 결과만 받는다. 카메라/마이크를 열지 않는다."""
        with self._lock:
            return self.context.ingest(snapshot)

    def refresh_candidates(self, *, force: bool = False) -> int:
        """센서 수신과 독립적으로 기억을 갱신하며 장애 시 저장된 후보를 보존한다."""
        if not self._refresh_lock.acquire(blocking=False):
            return 0
        try:
            with self._lock:
                now = utc(self.clock.now())
                if not force and self._last_refresh and (now - self._last_refresh).total_seconds() < self.settings.memory_refresh_seconds:
                    return 0
                self._last_refresh = now
            try:
                # 원격 조회 중에도 센서/사용자 응답/재생 ACK를 처리할 수 있도록 lock을 놓는다.
                facts = self.memory.retrieve()
                if not isinstance(facts, list):
                    raise ValueError("기억 조회 결과는 목록이어야 합니다.")
            except Exception as exc:
                # 예외 원문에는 URL/토큰/사용자 정보가 포함될 수 있어 종류만 기록한다.
                with self._lock:
                    self.last_memory_error = type(exc).__name__
                return 0
            with self._lock:
                self.last_memory_error = None
                eligible_facts = [fact for fact in facts if not (self.companion is not None and isinstance(fact, dict)
                                  and fact.get('scope') in ('private', 'sensitive'))]
                candidates = self.detector.detect(eligible_facts)
                if self.companion is not None:
                    candidates += self.companion.context_candidates(facts)
                added = sum(self.queue.add(candidate) for candidate in candidates)
                keys = {candidate.source_memory_id: candidate.dedup_key for candidate in candidates}
                for fact in facts:
                    if not isinstance(fact, dict) or fact.get("memory_id") is None:
                        continue
                    memory_id = str(fact["memory_id"])
                    self.queue.reconcile_source(memory_id, keys.get(memory_id), self.detector.identity_key(fact), memory_terminal_state(fact))
                return added
        finally:
            self._refresh_lock.release()

    def _record(self, decision_id: str, features: InterruptibilityFeatures, prediction: Prediction,
                action: DecisionAction, candidate: InterventionCandidate | None, reason: str,
                *, probe_id: str | None = None) -> dict[str, Any]:
        kind = OutputKind.PERMISSION if action == DecisionAction.ASK_PERMISSION else OutputKind.NOTIFICATION if action == DecisionAction.INTERVENE else None
        return {
            "decision_id": decision_id, "timestamp": utc(self.clock.now()).isoformat(),
            "candidate_id": candidate.candidate_id if candidate else None,
            "memory_trigger_reason": candidate.reason if candidate else None,
            "candidate": jsonable(candidate), "feature_schema_version": features.feature_schema_version,
            "initial_decision_at": utc(self.clock.now()).isoformat(),
            "initial_feature_vector": jsonable(features),
            "initial_prediction": prediction.value.value, "initial_prediction_reason": prediction.reason,
            "pre_playback_at": None, "pre_playback_feature_vector": None,
            "feature_vector": jsonable(features), "interruptibility_prediction": prediction.value.value,
            "prediction_reason": prediction.reason, "final_decision": action.value, "decision_reason": reason,
            "sampling_prediction": self._policy_metadata.get('sampling_prediction'),
            "sampling_reason": self._policy_metadata.get('sampling_reason'),
            "motion_band": motion_band(features.motion_now),
            "pipeline_schema_version": "3.0", "settings": jsonable(self._decision_settings),
            "base_settings": jsonable(self.settings), "policy": dict(self._policy_metadata),
            "sensor_profile": jsonable(self.sensor_profile),
            "situation": self.situation_provider() if self.situation_provider else None,
            "probe_id": probe_id, "output_id": decision_id if kind else None, "output_kind": kind.value if kind else None,
            "permission_state": "REQUESTED" if kind == OutputKind.PERMISSION else None,
            "permission_label": None, "permission_label_source": None, "permission_response_at": None,
            "intervention_executed": False, "probe_executed": False, "delivery_attempted": kind is not None,
            "output_submitted": False,
            "delivery_status": "SENDING" if kind else "NOT_ATTEMPTED", "delivered_at": None,
            "user_feedback": None, "feedback_label": None, "timing_label": None,
            "question_timing_label": None, "notification_timing_label": None,
            "helpfulness_label": None, "label_source": None, "memory_refresh_error": self.last_memory_error,
        }

    def tick(self) -> DecisionResult:
        """질문/응답 대기 중에는 새 질문을 만들지 않고, 유효한 YES만 알림에 소비한다."""
        self.refresh_candidates()
        result = self._decide()
        if isinstance(result, DecisionResult):
            return result
        # 외부 출력 함수가 다른 thread의 ACK를 기다릴 수 있으므로 Agent lock 밖에서 실행한다.
        receipt = self._deliver(result)
        with self._lock:
            self._last_wait = None  # 출력 시도 뒤의 첫 보류는 다시 기록한다.
            self.logger.finish_delivery(result.output_id, receipt.status, detail=receipt.detail, at=self.clock.now())
            self.permission.on_delivery(result.output_id)
            record = self.logger.get(result.output_id)
            # 반환 예측은 출력 직전에 기록된 것과 일치해야 한다. 답변 후 새 Feature로 바꾸지 않는다.
            prediction = Prediction(PredictionValue(record["interruptibility_prediction"]), record["prediction_reason"])
            return DecisionResult(result.decision_id, DecisionAction(record["final_decision"]), result.candidate_id,
                                  prediction, record["decision_reason"], DeliveryStatus(record["delivery_status"]),
                                  result.probe_id, result.output_id)

    def _decide(self) -> DecisionResult | InterventionMessage:
        """DB 예약과 상태 전환만 lock 안에서 수행한다. 여기서는 외부 출력을 호출하지 않는다."""
        with self._lock:
            self.permission.expire()
            now = utc(self.clock.now())
            features = self.extractor.extract(self.context)
            active = self.permission.active()
            collection = self.policies.current()
            if (not active and collection['collection'] and collection.get('continuous')
                    and (self.sensor_profile or {}).get('profile_version') in ('laptop-body-v3', 'laptop-pose-v4')
                    and not self.policies.collection_wait(now) and not self.queue.pending(now)):
                self.policies.add_trial_candidate(now)
            ready = self.queue.ready(now, retry_seconds=self.settings.retry_seconds)
            pending = ready or self.queue.pending(now)
            candidate = self.queue.get(active['candidate_id']) if active else pending[0] if pending else None
            self._decision_settings, self._policy_metadata = self.policies.policy_for(
                self.settings, self.sensor_profile, candidate.candidate_id if candidate else None)
            if type(self.predictor) is RuleBasedPredictor:
                self.predictor = RuleBasedPredictor(self._decision_settings)
            prediction = self.predictor.predict(features)
            if self.companion is not None:
                return self.companion.decide(self, features, prediction)
            gate_reason = self.intervention_gate() if self.intervention_gate else None
            proposal = prediction
            if self._policy_metadata.get('collection_strategy') == 'context_probe_v2':
                proposal = predict_research_probe(features, self._decision_settings, self._policy_metadata['sampling_quiet_seconds'])
                self._policy_metadata.update(sampling_prediction=proposal.value.value, sampling_reason=proposal.reason)
            if active:
                if active["state"] == "GRANTED" and self._notification_context_ok(features):
                    assert candidate is not None
                    return self._request_output(DecisionAction.INTERVENE, candidate, features, prediction, active["probe_id"])
                return self._wait(candidate, features, prediction, f"허용 질문 상태: {active['state']}", active["probe_id"])
            if candidate is None:
                action, reason = DecisionAction.IGNORE, "현재 유효한 개입 후보가 없습니다."
            elif not ready:
                action, reason = DecisionAction.WAIT, "후보 시작 시각/출력 확인/재시도 시각을 기다립니다."
                with self.store.lock:
                    row = self.store.connection.execute('SELECT deferred_until FROM candidates WHERE candidate_id=?',
                                                        (candidate.candidate_id,)).fetchone()
                if row and row['deferred_until']:
                    remaining = (datetime.fromisoformat(row['deferred_until'])-now).total_seconds()
                    if remaining > 0:
                        reason = f"재질문 대기: 약 {remaining:.0f}초 남았습니다. 그 뒤 최신 상황을 다시 판단합니다."
            elif gate_reason:
                action, reason = DecisionAction.WAIT, gate_reason
            elif proposal.value.value != "YES":
                action, reason = DecisionAction.WAIT, proposal.reason
            elif self.permission.cooldown_active():
                action, reason = DecisionAction.WAIT, "Cooldown 기간이므로 후보를 유지합니다."
            elif self.policies.collection_wait(now):
                action, reason = DecisionAction.WAIT, "데이터 수집 질문 간격을 기다립니다."
            else:
                assert candidate is not None
                return self._request_output(DecisionAction.ASK_PERMISSION, candidate, features, prediction)
            decision_id = self._log_hold(action, features, prediction, candidate, reason)
            return DecisionResult(decision_id, action, candidate.candidate_id if candidate else None, prediction, reason)

    def _log_hold(self, action: DecisionAction, features: InterruptibilityFeatures, prediction: Prediction,
                  candidate: InterventionCandidate | None, reason: str, probe_id: str | None = None) -> str:
        """보류 판단을 기록하고 ID를 반환한다. 중복 제거가 켜져 있으면 같은 상태는 한 번만 쓴다."""
        key = (action.value, reason, candidate.candidate_id if candidate else None, probe_id, prediction.value.value)
        if self.dedup_wait_records and self._last_wait and self._last_wait[0] == key:
            return self._last_wait[1]
        decision_id = uuid4().hex
        self.logger.log(self._record(decision_id, features, prediction, action, candidate, reason, probe_id=probe_id))
        self._last_wait = (key, decision_id)
        return decision_id

    def _wait(self, candidate: InterventionCandidate | None, features: InterruptibilityFeatures,
              prediction: Prediction, reason: str, probe_id: str | None = None) -> DecisionResult:
        decision_id = self._log_hold(DecisionAction.WAIT, features, prediction, candidate, reason, probe_id)
        return DecisionResult(decision_id, DecisionAction.WAIT, candidate.candidate_id if candidate else None,
                              prediction, reason, probe_id=probe_id)

    def _request_output(self, action: DecisionAction, candidate: InterventionCandidate,
                        features: InterruptibilityFeatures, prediction: Prediction,
                        probe_id: str | None = None) -> DecisionResult | InterventionMessage:
        decision_id = uuid4().hex
        probe_id = decision_id if action == DecisionAction.ASK_PERMISSION else probe_id
        reason = "개입 전에 사용자 허용을 질문합니다." if action == DecisionAction.ASK_PERMISSION else "사용자의 유효한 YES와 최신 상황을 확인했습니다."
        if action == DecisionAction.ASK_PERMISSION and self._policy_metadata.get('collection_strategy') == 'context_probe_v2':
            reason = '연구 수집: 운영 규칙의 예측과 별도로 지금 이야기해도 되는지 사용자에게 질문합니다.'
        record = self._record(decision_id, features, prediction, action, candidate, reason, probe_id=probe_id)
        reserved = (self.permission.reserve_question(candidate.candidate_id, record) if action == DecisionAction.ASK_PERMISSION
                    else self.permission.reserve_notification(probe_id, record))
        if not reserved:
            return self._wait(candidate, features, prediction, "다른 실행이 처리했거나 허용/후보가 더 이상 유효하지 않습니다.", probe_id)
        kind = OutputKind.PERMISSION if action == DecisionAction.ASK_PERMISSION else OutputKind.NOTIFICATION
        content = self.settings.question_text if kind == OutputKind.PERMISSION else candidate.intervention_content
        message = InterventionMessage(candidate.candidate_id, content, candidate.reason, candidate.priority,
                                      utc(self.clock.now()), decision_id, kind, decision_id, probe_id)
        return message

    def _notification_context_ok(self, features: InterruptibilityFeatures) -> bool:
        """YES 직후의 사용자 대답은 대화 이력이다. 현재 발화/부재/관측 중단만 다시 차단한다."""
        if self.intervention_gate and (self.intervention_gate() or features.person_count != 1):
            return False
        use_sound = (self.settings.require_sound_features or features.sound_data_age_sec is not None
                     or features.sound_rms_now is not None)
        sound_ok = (not use_sound or (features.sound_rms_now is not None
                    and features.sound_rms_now < self.settings.sound_block_rms
                    and features.sound_data_age_sec is not None
                    and 0 <= features.sound_data_age_sec <= self.settings.sensor_max_age_seconds))
        return (features.person_present is True and features.speech_active_now is False
                and features.camera_data_age_sec is not None and features.audio_data_age_sec is not None
                and 0 <= features.camera_data_age_sec <= self.settings.sensor_max_age_seconds
                and 0 <= features.audio_data_age_sec <= self.settings.sensor_max_age_seconds and sound_ok)

    def _deliver(self, message: InterventionMessage) -> DeliveryReceipt:
        try:
            receipt = self.output.deliver(message)
            if not isinstance(receipt, DeliveryReceipt) or receipt.status not in {
                    DeliveryStatus.ACCEPTED, DeliveryStatus.DELIVERED, DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN}:
                return DeliveryReceipt(DeliveryStatus.UNKNOWN, "출력 Adapter의 전달 결과 형식이 잘못되었습니다.")
            return receipt
        except Exception as exc:
            # 접수 후 timeout일 수 있다. 예외를 곧바로 미전송으로 단정해 반복 발화하지 않는다.
            return DeliveryReceipt(DeliveryStatus.UNKNOWN, f"출력 중 {type(exc).__name__}: 실제 전달 여부 확인 필요")

    async def tick_async(self) -> DecisionResult:
        """동기 네트워크/DB I/O가 이벤트 루프를 막지 않도록 분리한다."""
        return await asyncio.to_thread(self.tick)

    def confirm_delivery(self, decision_id: str, *, delivered: bool) -> None:
        """output_id를 사용해 질문 또는 본 알림의 실제 재생 완료를 따로 확인한다."""
        with self._lock:
            record = self.logger.get(decision_id)
            status = DeliveryStatus.DELIVERED if delivered else DeliveryStatus.FAILED
            if not delivered and record.get('output_kind') == 'DIRECT' and record.get('actual_audio_started_at'):
                # 일부라도 들렸을 수 있는 직접 발화는 실패로 재시도하지 않는다.
                status = DeliveryStatus.UNKNOWN
            self.logger.finish_delivery(decision_id, status, at=self.clock.now())
            self.permission.on_delivery(decision_id)
            self._last_wait = None

    def prepare_playback(self, output_id: str) -> bool:
        """호스트가 첫 오디오를 재생하기 직전에 호출한다. 지연된 출력의 상황을 재검사한다.

        False이면 재생하지 않아야 한다. 질문의 학습 Feature는 이 시점에 한 번만 고정한다.
        response.done는 실제 스피커 완료가 아니므로 여기서 전달 성공을 기록하지 않는다.
        """
        with self._lock:
            self.permission.expire()
            features = self.extractor.extract(self.context)
            reserved = self.logger.get(output_id)
            if reserved.get('output_kind') == 'DIALOGUE':
                return bool(self.dialogue and self.dialogue.prepare(output_id))
            if reserved.get('output_kind') == 'DIRECT':
                return bool(self.companion and self.companion.prepare(self, output_id))
            # 생성 대기 중 다음 수집 기준으로 바뀌지 않도록 질문 예약 당시 정책을 사용한다.
            predictor = self.predictor
            if type(predictor) is RuleBasedPredictor and reserved.get('settings'):
                reserved_settings = settings_from_dict(reserved['settings'])
                if reserved_settings != predictor.settings:
                    predictor = RuleBasedPredictor(reserved_settings)
            prediction = predictor.predict(features)
            proposal = prediction
            pinned_policy = reserved.get('policy') or {}
            if pinned_policy.get('collection_strategy') == 'context_probe_v2':
                proposal = predict_research_probe(features, settings_from_dict(reserved['settings']), pinned_policy['sampling_quiet_seconds'])
            # 예측 계산 후 DB 상태를 새로 읽는다. 다른 Controller의 ACK/YES를 오래된 payload로 덮지 않는다.
            with self.store.transaction():
                record, active = self.logger.get(output_id), self.permission.active()
                if (not active or record.get("probe_id") != active["probe_id"]
                        or record["delivery_status"] not in {"SENDING", "ACCEPTED"} or record.get("playback_started_at")):
                    return False
                if not self.queue.is_valid(active["candidate_id"], self.clock.now()):
                    self.confirm_delivery(output_id, delivered=False)
                    return False
                permission = record["output_kind"] == "PERMISSION"
                delay = (utc(self.clock.now()) - features.timestamp).total_seconds()
                # 계산 시점의 age뿐 아니라 예측/DB 대기 중 흘러간 시간까지 TTL에 반영한다.
                ages = (features.camera_data_age_sec, features.audio_data_age_sec)
                if self.settings.require_motion_features:
                    ages += (features.motion_data_age_sec,)
                if (self.settings.require_sound_features or features.sound_data_age_sec is not None
                        or features.sound_rms_now is not None):
                    ages += (features.sound_data_age_sec,)
                fresh = delay >= 0 and features.timestamp.isoformat() >= record["timestamp"] and all(age is not None and 0 <= age + delay <= self.settings.sensor_max_age_seconds
                                          for age in ages)
                policy_current = not record.get('policy') or record['policy'].get('revision') == self.policies.current()['revision']
                gate_ok = not self.intervention_gate or self.intervention_gate() is None
                allowed = fresh and gate_ok and (active["state"] == "REQUESTED" and proposal.value.value == "YES" and policy_current if permission else
                           active["state"] == "NOTIFICATION_PENDING" and active["notification_id"] == output_id
                           and active["deadline"] > utc(self.clock.now()).isoformat() and self._notification_context_ok(features))
                record.update(pre_playback_at=utc(self.clock.now()).isoformat(),
                              pre_playback_feature_vector=jsonable(features),
                              pre_playback_prediction=prediction.value.value, pre_playback_prediction_reason=prediction.reason,
                              pre_playback_situation=self.situation_provider() if self.situation_provider else None,
                              pre_playback_allowed=bool(allowed))
                self.logger._update(record)
                if not allowed:
                    self.confirm_delivery(output_id, delivered=False)
                    return False
                if allowed:
                    record.update(feature_vector=jsonable(features), interruptibility_prediction=prediction.value.value,
                                  prediction_reason=prediction.reason, motion_band=motion_band(features.motion_now))
                    if pinned_policy.get('collection_strategy') == 'context_probe_v2':
                        record.update(sampling_prediction=proposal.value.value, sampling_reason=proposal.reason)
                record["playback_started_at"] = utc(self.clock.now()).isoformat()
                record["feature_to_playback_delay_sec"] = delay
                self.logger._update(record)
            return True

    def handle_permission(self, probe_id: str, response: str, *, response_id: str | None = None,
                          responded_at: datetime | None = None, response_method: str = 'TEXT') -> PermissionResponse:
        """일반 대화의 '네'를 사용하지 않도록 호스트가 질문 ID와 사용자 turn ID를 연결한다."""
        with self._lock:
            return self.permission.respond(probe_id, response, response_id=response_id, responded_at=responded_at,
                                           response_method=response_method)

    def handle_completion(self, candidate_id: str, response: str) -> bool:
        """후보를 명시한 짧은 완료 답변만 처리한다. 부정/모호한 답변은 상태를 바꾸지 않는다."""
        normalized = " ".join(response.strip().rstrip(".!?。？！…").split())
        completed_answers = {"완료했어", "다 했어", "끝냈어", "이미 끝냈어", "그거 이미 끝냈어"}
        with self._lock:
            if normalized not in completed_answers or not self.queue.mark_completion(candidate_id, response):
                return False
            self.permission.expire()
        # 원격 메모 저장도 센서/응답 lock 밖에서 실행한다.
        self._sync_completion(candidate_id)
        return True

    def handle_response(self, candidate_id: str, response: str) -> bool:
        """기존 호출 호환용. 허용 응답은 handle_permission으로 전달해야 한다."""
        return self.handle_completion(candidate_id, response)

    def _sync_completion(self, candidate_id: str) -> bool:
        for row in self.queue.completion_sync_pending():
            if row["candidate_id"] != candidate_id:
                continue
            try:
                success = self.memory.mark_completed(row["source_memory_id"], row["completion_response"]) is True
            except Exception:
                success = False
            self.queue.mark_memory_sync(candidate_id, success)
            return success
        return False

    def retry_completion_sync(self) -> int:
        """원격 장애 뒤 명시적으로 완료 메모 동기화를 재시도한다. 센서마다 반복하지 않는다."""
        with self._lock:
            return sum(self._sync_completion(row["candidate_id"]) for row in self.queue.completion_sync_pending())

    def record_feedback(self, decision_id: str, feedback: str, *, timing_label: str | None = None,
                        helpfulness_label: str | None = None, label_source: str = "USER", **labels: Any) -> None:
        labels.setdefault("rated_at", self.clock.now())
        with self._lock:
            self.logger.record_feedback(decision_id, feedback, timing_label=timing_label,
                                        helpfulness_label=helpfulness_label, label_source=label_source, **labels)
