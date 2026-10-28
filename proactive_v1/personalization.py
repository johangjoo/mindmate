"""기존 SQLite 안에서 개인화 정책/검증 보고서/되돌리기 이력을 관리한다."""

from dataclasses import replace
from datetime import datetime, timezone, timedelta
import json
from typing import Any
from uuid import uuid4

from .calibration import (GRID, dataset_hash, environment_key, fingerprint, optimize,
                          prepare_samples)
from .config import Settings
from .models import InterventionCandidate, jsonable
from .storage import InterventionQueue, SQLiteStore


class PolicyRepository:
    """한 사용자 DB가 한 정책을 가진다. 원본 settings.json은 덮어쓰지 않는다."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store
        with store.transaction():
            store.connection.execute('CREATE TABLE IF NOT EXISTS policy_versions (revision INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL)')
            store.connection.execute('CREATE TABLE IF NOT EXISTS calibration_reports (report_id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            if not store.connection.execute('SELECT 1 FROM policy_versions LIMIT 1').fetchone():
                self._insert({'overrides': {}, 'collection': False, 'collection_interval_seconds': 300,
                              'seed': uuid4().hex, 'environment_key': None, 'action': 'INITIAL'})

    def _insert(self, state: dict[str, Any]) -> dict[str, Any]:
        state = {**state, 'changed_at': datetime.now(timezone.utc).isoformat()}
        state.pop('revision', None)
        cursor = self.store.connection.execute('INSERT INTO policy_versions(payload) VALUES (?)',
            (json.dumps(state, ensure_ascii=False, allow_nan=False),))
        return {**state, 'revision': cursor.lastrowid}

    def current(self) -> dict[str, Any]:
        with self.store.lock:
            row = self.store.connection.execute('SELECT revision,payload FROM policy_versions ORDER BY revision DESC LIMIT 1').fetchone()
            return {**json.loads(row['payload']), 'revision': row['revision']}

    def versions(self) -> list[dict[str, Any]]:
        with self.store.lock:
            rows = self.store.connection.execute('SELECT revision,payload FROM policy_versions ORDER BY revision DESC LIMIT 100').fetchall()
        return [{**json.loads(row['payload']), 'revision': row['revision']} for row in rows]

    def _check_revision(self, expected: int) -> dict[str, Any]:
        state = self.current()
        if state['revision'] != expected:
            raise ValueError('다른 화면에서 정책이 바뀌었습니다. 새로고침 후 다시 검증하세요.')
        return state

    def records(self) -> list[dict[str, Any]]:
        """매초 쌓이는 WAIT 대신 질문 테이블을 사용한다. 최신 질문 10,000개로 제한한다."""
        with self.store.lock:
            rows = self.store.connection.execute('''SELECT d.payload FROM permission_probes p
                JOIN decisions d ON d.decision_id=p.probe_id ORDER BY p.created_at DESC LIMIT 10000''').fetchall()
        return [json.loads(row['payload']) for row in rows]

    def context(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """실제 파이프라인이 남긴 설정을 기준으로 삼아 화면의 임의 기본값과 섞지 않는다."""
        with self.store.lock:
            row = self.store.connection.execute('SELECT payload FROM decisions ORDER BY rowid DESC LIMIT 1').fetchone()
        record = json.loads(row['payload']) if row else {}
        settings, profile = record.get('settings'), record.get('sensor_profile')
        if not settings or not profile or profile.get('profile_version') not in ('laptop-face-v2', 'laptop-body-v3', 'laptop-pose-v4'):
            raise ValueError('먼저 이 DB로 노트북 파이프라인을 실행해 실제 장치 기록을 남겨 주세요.')
        # 마지막 기록이 수집 모드의 실험 기준이어도 현재 운영 기준으로 비교한다.
        settings = record.get('base_settings') or settings
        state = self.current()
        if state['overrides'] and state.get('environment_key') == environment_key(settings, profile):
            settings = {**settings, **state['overrides']}
        return settings, profile

    def validate(self, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        """긴 비교 계산은 DB transaction 밖에서 수행하고 원본 질문은 수정하지 않는다."""
        state = self.current()
        settings, profile = self.context()
        report = optimize(self.records(), settings, profile, parameters)
        report['base_revision'] = state['revision']
        report['report_id'] = self.save_report(report)
        return report

    def save_report(self, report: dict[str, Any]) -> str:
        identity = uuid4().hex
        with self.store.transaction():
            self.store.connection.execute('INSERT INTO calibration_reports VALUES (?,?)',
                (identity, json.dumps({**report, 'created_at': datetime.now(timezone.utc).isoformat()}, ensure_ascii=False, allow_nan=False)))
        return identity

    def latest_report(self) -> dict[str, Any] | None:
        with self.store.lock:
            row = self.store.connection.execute('SELECT report_id,payload FROM calibration_reports ORDER BY rowid DESC LIMIT 1').fetchone()
        return {**json.loads(row['payload']), 'report_id': row['report_id']} if row else None

    def apply(self, report_id: str, expected_revision: int) -> dict[str, Any]:
        """검증 통과·동일 정책·동일 자료·동일 장치를 다시 확인한 뒤 원자적으로 적용한다."""
        with self.store.transaction():
            state = self._check_revision(expected_revision)
            row = self.store.connection.execute('SELECT payload FROM calibration_reports WHERE report_id=?', (report_id,)).fetchone()
            report = json.loads(row['payload']) if row else {}
            if not report.get('eligible') or report.get('base_revision') != expected_revision:
                raise ValueError('현재 정책에서 검증을 통과한 보고서만 적용할 수 있습니다.')
            settings, profile = self.context()
            if fingerprint(settings) != fingerprint(report['base_settings']) or environment_key(settings, profile) != report['environment_key']:
                raise ValueError('장치 또는 설정이 바뀌었습니다. 다시 검증하세요.')
            samples, _ = prepare_samples(self.records(), settings, profile)
            if dataset_hash(samples) != report['dataset_hash']:
                raise ValueError('응답 데이터가 바뀌었습니다. 새 자료로 다시 검증하세요.')
            return self._insert({**state, 'overrides': report['parameters'], 'collection': False,
                                 'environment_key': report['environment_key'], 'action': 'APPLY', 'report_id': report_id})

    def set_collection(self, enabled: bool, interval: int, expected_revision: int, continuous: bool = False) -> dict[str, Any]:
        """사용자가 명시적으로 연구 수집을 켠다. 이때만 질문/거절 대기를 수집 간격으로 바꾼다."""
        if type(enabled) is not bool or type(interval) is not int or not 30 <= interval <= 3600:
            raise ValueError('수집 간격은 30~3600초 정수여야 합니다.')
        if type(continuous) is not bool:
            raise ValueError('연속 수집 여부는 bool이어야 합니다.')
        with self.store.transaction():
            state = self._check_revision(expected_revision)
            return self._insert({**state, 'collection': enabled, 'collection_interval_seconds': interval, 'continuous': continuous,
                                 'action': 'COLLECTION_ON' if enabled else 'COLLECTION_OFF'})

    def restore(self, target_revision: int, expected_revision: int) -> dict[str, Any]:
        """과거 행을 삭제하지 않고 선택한 임계값으로 새 버전을 만든다. 수집은 꺼진다."""
        with self.store.transaction():
            self._check_revision(expected_revision)
            row = self.store.connection.execute('SELECT payload FROM policy_versions WHERE revision=?', (target_revision,)).fetchone()
            if not row:
                raise ValueError('복원할 버전이 없습니다.')
            target = json.loads(row['payload'])
            if target['overrides']:
                settings, profile = self.context()
                if target.get('environment_key') != environment_key(settings, profile):
                    raise ValueError('현재 장치/측정 설정과 호환되지 않는 과거 버전입니다.')
            return self._insert({**target, 'collection': False, 'action': 'RESTORE', 'restored_from': target_revision})

    def policy_for(self, base: Settings, profile: dict[str, Any] | None,
                   candidate_id: str | None = None) -> tuple[Settings, dict[str, Any]]:
        """운영 정책 또는 재시작해도 같은 수집 기준을 반환한다. 센서 Feature 정의는 고정한다."""
        state = self.current()
        overrides = state['overrides']
        compatible = not overrides or state.get('environment_key') == environment_key(jsonable(base), profile or {})
        effective = replace(base, **overrides) if compatible else base
        metadata = {'revision': state['revision'], 'collection': False, 'compatible': compatible,
                    'collection_interval_seconds': state['collection_interval_seconds'],
                    'continuous': state.get('continuous', False),
                    'collection_enabled': state['collection'], 'parameters': {k: getattr(effective, k) for k in GRID}}
        if state['collection'] and candidate_id and (profile or {}).get('profile_version') in ('laptop-face-v2', 'laptop-body-v3', 'laptop-pose-v4'):
            with self.store.lock:
                last = self.store.connection.execute('SELECT probe_id FROM permission_probes ORDER BY created_at DESC,rowid DESC LIMIT 1').fetchone()
            # 하나의 기회에서 매 tick 다시 뽑으면 가장 느슨한 기준만 채택된다. 직전 질문 ID로 고정한다.
            assignment = fingerprint([state['seed'], candidate_id, last['probe_id'] if last else None])
            arm = int(assignment[:8], 16) % 3
            metadata.update(collection=True, arm=arm, assignment_probability=1/3,
                            collection_strategy='context_probe_v2', sampling_quiet_seconds=(5, 8, 12)[arm],
                            assignment_id=assignment, parameters={k: getattr(effective, k) for k in GRID})
        return effective, metadata

    def collection_wait(self, now: datetime) -> bool:
        state = self.current()
        if not state['collection']:
            return False
        with self.store.lock:
            row = self.store.connection.execute('SELECT MAX(created_at) AS at FROM permission_probes').fetchone()
        return bool(row['at'] and (now-datetime.fromisoformat(row['at'])).total_seconds() < state['collection_interval_seconds'])

    def add_trial_candidate(self, now: datetime | None = None) -> str:
        """시험 버튼 또는 명시적으로 켠 연속 연구 수집의 후보. 원격 기억에는 쓰지 않는다."""
        now, identity = now or datetime.now(timezone.utc), uuid4().hex
        source = 'collection-trial:' + identity
        queue = InterventionQueue(self.store)
        with self.store.transaction():
            pending = self.store.connection.execute("SELECT 1 FROM candidates WHERE source_memory_id LIKE 'collection-trial:%' AND status='PENDING' AND expires_at>?", (now.isoformat(),)).fetchone()
            if pending:
                raise ValueError('이미 대기 중인 수집 시험 후보가 있습니다.')
            queue.add(InterventionCandidate(identity, source, '개입 시점 데이터 수집 시험 알림입니다.',
                '사용자가 활성화한 연구 수집의 시험 후보 (실제 장기기억 아님)', 1, now, now,
                now + timedelta(hours=24), source))
        return identity
