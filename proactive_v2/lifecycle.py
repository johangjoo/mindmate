"""SQLite 판단 기록과 실행별 이벤트 폴더의 보관 정책. 기존 DB를 교체하지 않고 오래된 행만 지운다.

보호 규칙
- SENDING/ACCEPTED/UNKNOWN 출력과 그 후보는 기간과 무관하게 지우지 않는다.
- 후보(중복 방지 키)는 서버 future-task에서 온 것만, 종료 상태이고 일정 종료 후 task_history_days가
  지난 경우에만 지운다. future-task 검출기는 지난 날짜를 다시 후보로 만들지 않으므로 재알림이 없다.
- 각 삭제는 작은 transaction 묶음으로 실행해 판단/재생 thread가 오래 기다리지 않게 한다.
"""
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
import shutil
import time
from typing import Any

# V1 공용 모듈 재사용. mindmate 패키지 실행(main.py 패키지 모드)과 프로젝트 루트 실행을 모두 지원한다.
if __package__.startswith('mindmate.'):
    from ..proactive_v1.clock import utc
else:
    from proactive_v1.clock import utc

ACTIVE_PROBES = ('REQUESTED', 'AWAITING_RESPONSE', 'GRANTED', 'NOTIFICATION_PENDING', 'UNRESOLVED')
ERROR_EVENTS = ('vlm_failed', 'vlm_result_invalid', 'sensor_unavailable', 'sensor_close_error', 'voice_unavailable',
                'voice_error', 'playback_error', 'decision_error', 'memory_error', 'presence_sensor_error',
                'maintenance_error', 'output_request_expired')
RUN_FOLDER = re.compile(r'^\d{8}T\d{6}-[0-9a-f]{8}$')


@dataclass(frozen=True, slots=True)
class RetentionSettings:
    enabled: bool = False
    decision_days: float = 7.0         # 반복 없는 일반 판단·상태 전환 기록
    observation_days: float = 7.0      # 모델 관측 원문 기록
    error_days: float = 30.0           # 오류가 있는 실행 폴더
    stats_days: float = 30.0           # 일별 운영 통계
    task_history_days: float = 30.0    # 원본 Task 종료/만료 확인 후 전달 이력
    interval_seconds: float = 86400.0
    max_idle_wait_seconds: float = 43200.0  # IDLE이 오지 않아도 이 시간 이상 늦추지 않는다.
    batch_size: int = 500

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError('retention.enabled must be bool')
        for item in fields(self):
            value = getattr(self, item.name)
            if item.name in ('enabled', 'batch_size'):
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'retention.{item.name} must be positive')
        if type(self.batch_size) is not int or not 10 <= self.batch_size <= 10000:
            raise ValueError('retention.batch_size must be 10..10000')

    @classmethod
    def from_dict(cls, data: dict) -> 'RetentionSettings':
        if not isinstance(data, dict) or set(data) - {f.name for f in fields(cls)}:
            raise ValueError('unknown retention setting')
        return cls(**data)


def _ensure_tables(store) -> None:
    with store.transaction():
        store.connection.execute('CREATE TABLE IF NOT EXISTS maintenance_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        store.connection.execute('''CREATE TABLE IF NOT EXISTS operation_stats (
            day TEXT PRIMARY KEY, payload TEXT NOT NULL, recorded_at TEXT NOT NULL)''')


def _size(store) -> dict[str, int]:
    with store.lock:
        pages = store.connection.execute('PRAGMA page_count').fetchone()[0]
        size = store.connection.execute('PRAGMA page_size').fetchone()[0]
        free = store.connection.execute('PRAGMA freelist_count').fetchone()[0]
    return dict(bytes=pages * size, free_bytes=free * size)


def last_cleanup(store) -> datetime | None:
    _ensure_tables(store)
    with store.lock:
        row = store.connection.execute("SELECT value FROM maintenance_state WHERE key='last_cleanup_at'").fetchone()
    return datetime.fromisoformat(row[0]) if row else None


def cleanup_due(store, settings: RetentionSettings, now: datetime, *, idle: bool) -> bool:
    """하루 1회. 가능하면 IDLE에서 실행하되 max_idle_wait_seconds 이상 미루지 않는다. 재시작에도 DB 기준을 쓴다."""
    if not settings.enabled:
        return False
    last = last_cleanup(store)
    if last is None:
        return True
    elapsed = (utc(now) - last).total_seconds()
    if elapsed < 0:  # 시스템 시각이 뒤로 갔다. 다음 정상 시각까지 기다리지 않고 한 번 실행한다.
        return True
    return elapsed >= settings.interval_seconds and (idle or elapsed >= settings.interval_seconds + settings.max_idle_wait_seconds)


def _delete_batches(store, sql: str, args: tuple, batch: int) -> int:
    """rowid 묶음으로 지운다. 묶음 사이에 lock을 놓아 다른 thread가 진행할 수 있게 한다."""
    total = 0
    while True:
        with store.transaction():
            count = store.connection.execute(sql + ' LIMIT ?)', (*args, batch)).rowcount
        total += count
        if count < batch:
            return total
        time.sleep(0)


def _table_exists(store, name: str) -> bool:
    with store.lock:
        return store.connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def cleanup_database(store, settings: RetentionSettings, now: datetime) -> dict[str, Any]:
    _ensure_tables(store)
    now = utc(now)
    before = _size(store)
    day_ago = (now - timedelta(days=1)).isoformat()
    with store.lock:
        counts = {f'{kind or "HOLD"}:{status}': n for kind, status, n in store.connection.execute(
            """SELECT json_extract(payload,'$.output_kind'), json_extract(payload,'$.delivery_status'), COUNT(*)
               FROM decisions WHERE timestamp>=? GROUP BY 1,2""", (day_ago,)).fetchall()}
    decision_cutoff = (now - timedelta(days=settings.decision_days)).isoformat()
    task_cutoff = (now - timedelta(days=settings.task_history_days)).isoformat()
    batch = settings.batch_size
    deleted: dict[str, int] = {}
    # 1) 출력이 아닌 판단(WAIT/IGNORE): 일반 판단 보관 기간.
    deleted['hold_decisions'] = _delete_batches(store, """DELETE FROM decisions WHERE rowid IN (
        SELECT rowid FROM decisions WHERE json_extract(payload,'$.output_kind') IS NULL AND timestamp<?""",
        (decision_cutoff,), batch)
    # 2) 확정된 출력 이력: 후보가 종료/삭제되고 일정 종료 후 보관 기간이 지난 경우만.
    deleted['output_decisions'] = _delete_batches(store, """DELETE FROM decisions WHERE rowid IN (
        SELECT d.rowid FROM decisions d LEFT JOIN candidates c ON c.candidate_id=d.candidate_id
        WHERE json_extract(d.payload,'$.output_kind') IS NOT NULL AND d.timestamp<?
        AND json_extract(d.payload,'$.delivery_status') IN ('DELIVERED','FAILED')
        AND (c.candidate_id IS NULL OR (c.status<>'PENDING' AND c.expires_at<?))""",
        (task_cutoff, task_cutoff), batch)
    # 3) 중복 방지 후보: 서버 Task 출처, 종료 상태, 미확정 전달/동기화/진행 중 질문 없음, 일정 종료 후 보관 기간 경과.
    deleted['candidates'] = _delete_batches(store, """DELETE FROM candidates WHERE rowid IN (
        SELECT c.rowid FROM candidates c WHERE c.source_memory_id LIKE 'future-task:%'
        AND c.status IN ('DELIVERED','COMPLETED','CANCELLED','EXPIRED') AND c.expires_at<?
        AND c.delivery_status NOT IN ('SENDING','ACCEPTED','UNKNOWN')
        AND c.memory_sync_status NOT IN ('PENDING','FAILED')
        AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.candidate_id=c.candidate_id)
        AND NOT EXISTS (SELECT 1 FROM permission_probes p WHERE p.candidate_id=c.candidate_id
                        AND p.state IN ('REQUESTED','AWAITING_RESPONSE','GRANTED','NOTIFICATION_PENDING','UNRESOLVED'))""",
        (task_cutoff,), batch)
    with store.transaction():
        deleted['candidate_sources'] = store.connection.execute("""DELETE FROM candidate_sources
            WHERE candidate_id NOT IN (SELECT candidate_id FROM candidates)""").rowcount
    deleted['permission_probes'] = _delete_batches(store, """DELETE FROM permission_probes WHERE rowid IN (
        SELECT rowid FROM permission_probes WHERE created_at<? AND state NOT IN
        ('REQUESTED','AWAITING_RESPONSE','GRANTED','NOTIFICATION_PENDING','UNRESOLVED')""", (task_cutoff,), batch)
    deleted['permission_response_events'] = _delete_batches(store, """DELETE FROM permission_response_events
        WHERE rowid IN (SELECT rowid FROM permission_response_events WHERE timestamp<?
        AND probe_id NOT IN (SELECT probe_id FROM permission_probes)""", (task_cutoff,), batch)
    observation_cutoff = (now - timedelta(days=settings.observation_days)).isoformat()
    for table in ('visual_intent_observations', 'scene_observations'):
        if _table_exists(store, table):
            deleted[table] = _delete_batches(store, f"""DELETE FROM {table} WHERE rowid IN (
                SELECT rowid FROM {table} WHERE received_at<?""", (observation_cutoff,), batch)
    stats_cutoff = (now - timedelta(days=settings.stats_days)).date().isoformat()
    with store.transaction():
        deleted['operation_stats'] = store.connection.execute('DELETE FROM operation_stats WHERE day<?',
                                                              (stats_cutoff,)).rowcount
    with store.lock:
        journal = store.connection.execute('PRAGMA journal_mode').fetchone()[0]
        if str(journal).lower() == 'wal':
            store.connection.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        store.connection.execute('PRAGMA optimize')
    after = _size(store)
    summary = dict(day=now.date().isoformat(), last_24h_decisions=counts, deleted=deleted,
                   bytes_before=before['bytes'], bytes_after=after['bytes'], free_bytes_after=after['free_bytes'],
                   journal_mode=journal)
    with store.transaction():
        store.connection.execute('INSERT OR REPLACE INTO operation_stats(day,payload,recorded_at) VALUES (?,?,?)',
                                 (summary['day'], json.dumps(summary, ensure_ascii=False), now.isoformat()))
        store.connection.execute("INSERT OR REPLACE INTO maintenance_state(key,value) VALUES ('last_cleanup_at',?)",
                                 (now.isoformat(),))
    return summary


def _has_error(folder: Path) -> bool:
    markers = [f'"type": "{name}"'.encode() for name in ERROR_EVENTS]
    for path in folder.glob('events.jsonl*'):
        with path.open('rb') as handle:
            tail = b''
            while chunk := handle.read(1 << 20):
                data = tail + chunk
                if any(marker in data for marker in markers):
                    return True
                tail = data[-64:]
    return False


def cleanup_run_folders(base: Path, current: Path, settings: RetentionSettings, now_ts: float) -> dict[str, int]:
    """실행별 events.jsonl 폴더. 현재 실행·참가자 라벨·테스트 입력이 있는 폴더는 보존한다."""
    result = dict(removed=0, kept_error=0, protected=0)
    base = Path(base).resolve()
    if not base.is_dir():
        return result
    current = Path(current).resolve()
    for folder in base.iterdir():
        if not folder.is_dir() or not RUN_FOLDER.match(folder.name) or folder.resolve() == current:
            continue
        if (folder / 'participant_labels.jsonl').exists() or (folder / 'test_input').exists():
            result['protected'] += 1
            continue
        files = [path for path in folder.rglob('*') if path.is_file()]
        newest = max((path.stat().st_mtime for path in files), default=folder.stat().st_mtime)
        age_days = (now_ts - newest) / 86400
        if age_days <= settings.decision_days:
            continue
        if age_days <= settings.error_days and _has_error(folder):
            result['kept_error'] += 1
            continue
        if folder.resolve().parent != base:
            continue
        shutil.rmtree(folder)
        result['removed'] += 1
    return result
