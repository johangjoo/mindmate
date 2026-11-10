"""직접 개입의 강도 정책. 시각 판단과 permission 상태를 변경하지 않는다."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Any
from uuid import uuid4

from .clock import utc
from .models import DecisionAction, DeliveryStatus, InterventionCandidate, InterventionMessage, OutputKind, jsonable


@dataclass(frozen=True)
class LevelPolicy:
    min_interval_seconds: int
    min_task_priority: int
    imminent_seconds: int
    allow_context: bool = False
    context_max_age_seconds: int = 7 * 86400
    no_response_seconds: int = 600

    def __post_init__(self) -> None:
        if (type(self.min_interval_seconds) is not int or self.min_interval_seconds < 300
                or type(self.no_response_seconds) is not int or self.no_response_seconds < 300
                or type(self.min_task_priority) is not int or not 1 <= self.min_task_priority <= 5
                or type(self.imminent_seconds) is not int or self.imminent_seconds <= 0
                or type(self.context_max_age_seconds) is not int or self.context_max_age_seconds <= 0
                or type(self.allow_context) is not bool):
            raise ValueError('강도 정책 수치가 올바르지 않습니다. 운영 간격 하한은 300초입니다.')


# 기존 운영 쿨다운 300초를 하한으로 한다. 실사용 빈도 최적값으로 검증된 수치는 아니다.
LEVELS = {
    'low': LevelPolicy(1800, 4, 1800),
    'medium': LevelPolicy(600, 1, 86400),
    'high': LevelPolicy(300, 1, 86400, allow_context=True),
}
_UNSET = object()


class Preferences:
    """인증 서버가 아닌 로컬 사용자 설정 저장소. 사용자 ID는 호스트가 고정한다."""

    def __init__(self, store, user_id: str) -> None:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError('사용자 식별자가 필요합니다.')
        self.store, self.user_id = store, user_id
        with store.transaction():
            store.connection.execute('''CREATE TABLE IF NOT EXISTS companion_preferences (
                user_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL, level TEXT NOT NULL,
                revision INTEGER NOT NULL, updated_at TEXT NOT NULL)''')
            store.connection.execute('INSERT OR IGNORE INTO companion_preferences VALUES (?,1,?,0,?)',
                (user_id, 'medium', datetime.now(timezone.utc).isoformat()))

    def get(self) -> dict[str, Any]:
        with self.store.lock:
            row = self.store.connection.execute('SELECT * FROM companion_preferences WHERE user_id=?',
                                                (self.user_id,)).fetchone()
            if row['level'] not in LEVELS or row['enabled'] not in (0, 1):
                raise ValueError('저장된 강도 설정이 올바르지 않습니다.')
            return dict(proactive_enabled=bool(row['enabled']), proactive_level=row['level'],
                        revision=row['revision'], updated_at=row['updated_at'])

    def update(self, *, proactive_enabled: Any = _UNSET, proactive_level: Any = _UNSET) -> dict[str, Any]:
        if proactive_enabled is not _UNSET and type(proactive_enabled) is not bool:
            raise ValueError('proactive_enabled는 bool이어야 합니다.')
        if proactive_level is not _UNSET and (not isinstance(proactive_level, str) or proactive_level not in LEVELS):
            raise ValueError('강도는 low, medium, high 중 하나여야 합니다.')
        with self.store.transaction():
            current = self.get()
            enabled = current['proactive_enabled'] if proactive_enabled is _UNSET else proactive_enabled
            level = current['proactive_level'] if proactive_level is _UNSET else proactive_level
            self.store.connection.execute('''UPDATE companion_preferences SET enabled=?,level=?,
                revision=revision+1,updated_at=? WHERE user_id=?''',
                (int(enabled), level, datetime.now(timezone.utc).isoformat(), self.user_id))
            return self.get()


class CompanionPolicy:
    """예약/재생 때 동일한 현재 정책을 평가한다. 설정 변경은 이력을 초기화하지 않는다."""

    def __init__(self, preferences: Preferences, clock, levels: dict[str, LevelPolicy] | None = None) -> None:
        self.preferences, self.clock = preferences, clock
        self.levels = levels or LEVELS

    def eligible(self, candidate: InterventionCandidate) -> bool:
        settings = self.preferences.get()
        policy = self.levels[settings['proactive_level']]
        if not settings['proactive_enabled']:
            return False
        if candidate.context_kind == 'interest':
            return policy.allow_context
        imminent = (candidate.deadline_at is not None and
                    0 < (datetime.fromisoformat(candidate.deadline_at) - utc(self.clock.now())).total_seconds() <= policy.imminent_seconds)
        return candidate.priority >= policy.min_task_priority or imminent

    def context_candidates(self, facts: list[dict]) -> list[InterventionCandidate]:
        """최근의 명시적 관심사만 사용한다. 미관측 활동/시간만으로 대화를 만들지 않는다."""
        now = utc(self.clock.now())
        lifetime = self.levels['high'].context_max_age_seconds
        result = []
        for fact in facts:
            try:
                confidence = float(fact.get('confidence', 0))
                if (fact.get('memory_type') != 'interest' or not fact.get('memory_id')
                        or fact.get('scope') in ('blocked', 'private', 'sensitive')
                        or fact.get('selection_status') in ('blocked', 'archived')
                        or fact.get('validity_status') in ('outdated', 'uncertain')
                        or fact.get('status') in ('cancelled', 'completed', 'expired')
                        or not math.isfinite(confidence) or not .8 <= confidence <= 1):
                    continue
                content = fact.get('content', '').strip()
                created = datetime.fromisoformat(fact['created_at'].replace('Z', '+00:00'))
                if created.tzinfo is None or not 0 <= (now-created).total_seconds() < lifetime or not 0 < len(content) <= 240:
                    continue
                expiry = created + timedelta(seconds=lifetime)
                if fact.get('valid_until'):
                    expiry = min(expiry, datetime.fromisoformat(fact['valid_until'].replace('Z', '+00:00')))
                if expiry <= now:
                    continue
                key = hashlib.sha256(('interest|'+' '.join(content.lower().split())).encode()).hexdigest()
                result.append(InterventionCandidate(key[:32], str(fact['memory_id']),
                    f'전에 남겨 주신 관심사인 “{content}”에 관해 이야기해 볼까요?',
                    '저장된 최근 관심사', 1, created, now, expiry, key, context_kind='interest'))
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        return result

    def hold_reason(self, agent, *, exclude: str | None = None) -> str | None:
        pref = self.preferences.get()
        if not pref['proactive_enabled']:
            return 'proactive_off'
        policy = self.levels[pref['proactive_level']]
        now = utc(self.clock.now())
        if agent.dialogue and agent.dialogue.origin and agent.dialogue.until and now <= agent.dialogue.until:
            return 'active_companion_dialogue'
        # 예약/ACK 이력은 재시작과 강도 변경 후에도 그대로 유지한다.
        # 판단 결과에 영향을 줄 수 있는 직접 출력만 읽는다: 간격 안의 최근 출력, 미확정 출력, 거절 보류.
        # 전달 시각(delivered_at)은 예약 시각 뒤이므로 ACK 기한과 재생 여유만큼 창을 넓힌다.
        window = (max(policy.min_interval_seconds, policy.no_response_seconds)
                  + agent.settings.output_ack_timeout_seconds + 60)
        since = (now - timedelta(seconds=window)).isoformat()
        with agent.store.lock:
            rows = agent.store.connection.execute("""SELECT payload FROM decisions
                WHERE json_extract(payload,'$.output_kind')='DIRECT'
                AND (timestamp>=? OR json_extract(payload,'$.delivery_status') IN ('SENDING','ACCEPTED')
                     OR json_extract(payload,'$.direct_declined_until')>?)""", (since, now.isoformat())).fetchall()
        for row in rows:
            record = json.loads(row['payload'])
            if record['output_id'] == exclude:
                continue
            if record.get('direct_declined_until') and record['direct_declined_until'] > now.isoformat():
                return 'direct_decline_cooldown'
            status = record['delivery_status']
            age = (now-datetime.fromisoformat(record['timestamp'])).total_seconds()
            if status in ('SENDING', 'ACCEPTED') and age <= agent.settings.output_ack_timeout_seconds:
                return 'direct_output_pending'
            if status in ('SENDING', 'ACCEPTED'):
                agent.logger.finish_delivery(record['output_id'], DeliveryStatus.UNKNOWN, at=now,
                                             detail='직접 출력 ACK 기한 만료: 자동 재전송하지 않음')
            if status != 'FAILED':
                anchor = record.get('delivered_at') or record['timestamp']
                interval = policy.min_interval_seconds
                if not record.get('user_response_at'):
                    interval = max(interval, policy.no_response_seconds)
                if (now-datetime.fromisoformat(anchor)).total_seconds() < interval:
                    return 'direct_cooldown_or_no_response'
        with agent.store.lock:
            old = agent.store.connection.execute("SELECT MAX(created_at) FROM permission_probes WHERE state<>'FAILED'").fetchone()[0]
        if agent.permission.active() or (old and (now-datetime.fromisoformat(old)).total_seconds() < agent.settings.cooldown_seconds):
            return 'existing_permission_or_cooldown'
        # 이전 거절/미응답의 전역 보류도 직접 모드에서 유지한다.
        with agent.store.lock:
            deferred = agent.store.connection.execute('SELECT MAX(deferred_until) FROM candidates').fetchone()[0]
        if deferred and deferred > now.isoformat():
            return 'existing_deferred_cooldown'
        return None

    def rank_candidates(self, candidates: list[InterventionCandidate]) -> list[InterventionCandidate]:
        return candidates

    def decide(self, agent, features, prediction):
        now = utc(self.clock.now())
        with agent.store.transaction():
            ready = self.rank_candidates(agent.queue.ready(now, retry_seconds=agent.settings.retry_seconds))
            candidate = next((c for c in ready if self.eligible(c)), None)
            reason = self.hold_reason(agent)
            reason = reason or (agent.intervention_gate() if agent.intervention_gate else None)
            if prediction.value.value != 'YES':
                reason = reason or prediction.reason
            if candidate is None:
                reason = reason or '현재 강도에서 허용하는 유효 Task/기억이 없습니다.'
            if reason:
                return agent._wait(candidate, features, prediction, reason)
            output_id = uuid4().hex
            record = agent._record(output_id, features, prediction, DecisionAction.INTERVENE,
                                   candidate, '현재 강도와 최신 휴식/안전 조건에 따른 직접 개입')
            record.update(output_kind='DIRECT', companion_settings=self.preferences.get())
            agent.logger._insert(record)
            agent.store.connection.execute("UPDATE candidates SET delivery_status='SENDING',attempted_at=? WHERE candidate_id=?",
                                           (now.isoformat(), candidate.candidate_id))
            return InterventionMessage(candidate.candidate_id, candidate.intervention_content, candidate.reason,
                                       candidate.priority, now, output_id, OutputKind.DIRECT, output_id, None)

    def prepare(self, agent, output_id: str) -> bool:
        with agent.store.transaction():
            record = agent.logger.get(output_id)
            if record['delivery_status'] not in ('SENDING', 'ACCEPTED') or record.get('playback_started_at'):
                return False
            features = agent.extractor.extract(agent.context)
            prediction = agent.predictor.predict(features)
            candidate = agent.queue.get(record['candidate_id'])
            now = utc(self.clock.now())
            reason = self.hold_reason(agent, exclude=output_id)
            reason = reason or (agent.intervention_gate() if agent.intervention_gate else None)
            fresh = all(age is not None and 0 <= age <= agent.settings.sensor_max_age_seconds
                        for age in (features.camera_data_age_sec, features.audio_data_age_sec))
            allowed = (not reason and fresh and prediction.value.value == 'YES' and candidate is not None
                       and agent.queue.is_valid(candidate.candidate_id, now) and self.eligible(candidate)
                       and 0 <= (now-datetime.fromisoformat(record['timestamp'])).total_seconds() <= agent.settings.output_ack_timeout_seconds)
            record.update(pre_playback_at=now.isoformat(), pre_playback_allowed=bool(allowed),
                pre_playback_feature_vector=jsonable(features), pre_playback_prediction=prediction.value.value,
                pre_playback_situation=agent.situation_provider() if agent.situation_provider else None,
                applied_companion_settings=self.preferences.get(), direct_hold_reason=reason)
            if allowed:
                record['playback_started_at'] = now.isoformat()
            agent.logger._update(record)
            if not allowed:
                agent.confirm_delivery(output_id, delivered=False)
            return bool(allowed)
