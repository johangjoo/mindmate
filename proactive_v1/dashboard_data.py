"""화면용 읽기 전용 조회와 파일 내보내기. 기존 SQLite 기록을 수정하지 않는다."""

from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from queue import Empty, Queue
import sqlite3
import threading
import time
from typing import Any, Iterator
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
FILTERS = {'all', 'questions', 'labelled', 'schema2', 'schema3', 'schema4'}


def matches_filter(record: dict[str, Any], name: str) -> bool:
    if name == 'all':
        return True
    if name == 'schema2':
        return record.get('feature_schema_version') == '2.0'
    if name == 'schema4':
        return record.get('feature_schema_version') == '4.0'
    if name == 'schema3':
        return record.get('feature_schema_version') == '3.0'
    return record.get('output_kind') == 'PERMISSION' and (
        name == 'questions' or record.get('permission_label') in {'YES', 'NO'})


def display_value(value: Any, digits: int = 3) -> str:
    """모르는 값을 0이나 False로 표시하지 않는다."""
    if value is None:
        return 'UNKNOWN'
    if type(value) is bool:
        return '예' if value else '아니오'
    return f'{value:.{digits}f}' if isinstance(value, float) else str(value)


def local_time(value: str | None) -> str:
    """로그 UTC 시각을 사용자 시간대인 한국 시각으로 표시한다."""
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(KST).strftime('%m-%d %H:%M:%S')
    except (ValueError, AttributeError):
        return 'UNKNOWN'


def history_values(record: dict[str, Any]) -> tuple[str, ...]:
    """목록 표시값만 만든다. 1.0의 혼합 음성값을 새 VAD라고 부르지 않는다."""
    feature = record.get('feature_vector') or {}
    schema = record.get('feature_schema_version') or feature.get('feature_schema_version')
    vad = display_value(feature.get('speech_active_now')) if schema in ('2.0', '3.0', '4.0') else '구버전 혼합값'
    return (local_time(record.get('timestamp')), display_value(schema), vad,
            display_value(feature.get('sound_rms_now'), 4), display_value(record.get('interruptibility_prediction')),
            display_value(record.get('final_decision')), permission_display(record),
            record.get('delivery_status') or '미시도')


def permission_display(record: dict[str, Any]) -> str:
    """레이블 미확정의 원인을 구분한다. 질문하지 않은 WAIT를 미응답이라고 표시하지 않는다."""
    if record.get('permission_label') in ('YES', 'NO'):
        return record['permission_label']
    if record.get('output_kind') != 'PERMISSION':
        return '질문 아님'
    if record.get('transcription_failed'):
        return '음성 인식 실패'
    if record.get('permission_response_reason') == 'AMBIGUOUS':
        return 'YES/NO 판독 불가'
    state = record.get('permission_state')
    if state == 'AWAITING_RESPONSE':
        return '음성 전사 대기' if record.get('transcription_pending') else '응답 대기'
    if state == 'TIMED_OUT':
        return '전사 시간 초과' if record.get('transcription_pending') else '미응답 시간 초과'
    return {'REQUESTED': '질문 생성/재생 대기', 'FAILED': '질문 전달 실패',
            'UNRESOLVED': '전달 확인 필요', 'CANCELLED': '질문 취소'}.get(state, '미평가')


class DecisionHistory:
    """별도 SQLite read-only 연결로 실행 중 DB를 읽는다. 한 화면은 최대 200행이다."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        if not self.path.is_relative_to(ROOT):
            raise ValueError('화면의 DB 경로는 proactive_v1 내부여야 합니다.')

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        if not self.path.is_file():
            raise FileNotFoundError('저장 DB가 아직 없습니다. 파이프라인을 먼저 실행하세요.')
        connection = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=.2)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute('BEGIN')
            yield connection
        finally:
            connection.close()

    def read_page(self, *, limit: int = 200, before_rowid: int | None = None,
                  filter_name: str = 'all', selected_id: str | None = None) -> dict[str, Any]:
        """생성 순서로 페이지를 읽고 같은 행의 늦은 ACK/응답 갱신도 매번 반영한다."""
        if filter_name not in FILTERS or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('조회 필터나 행 제한이 올바르지 않습니다.')
        if before_rowid is not None and (type(before_rowid) is not int or before_rowid <= 0):
            raise ValueError('이전 페이지 위치가 올바르지 않습니다.')
        with self._read() as connection:
            latest = connection.execute('SELECT rowid,payload FROM decisions ORDER BY rowid DESC LIMIT 1').fetchone()
            selected = connection.execute('SELECT payload FROM decisions WHERE decision_id=?', (selected_id,)).fetchone() if selected_id else None
            question = connection.execute('SELECT d.payload,p.deadline FROM permission_probes p JOIN decisions d ON d.decision_id=p.probe_id ORDER BY p.rowid DESC LIMIT 1').fetchone()
        # 갱신 때마다 전체 JSON을 훑지 않는다. 짧게 읽고 잠금을 해제한 뒤 JSON을 분석한다.
        records, cursor, scanned, exhausted = [], before_rowid, 0, False
        started = time.monotonic()
        while len(records) < limit and scanned < 2000 and time.monotonic() - started < .15:
            with self._read() as connection:
                where = 'WHERE rowid<?' if cursor is not None else ''
                params = (cursor, 200) if cursor is not None else (200,)
                rows = connection.execute(f'SELECT rowid,payload FROM decisions {where} ORDER BY rowid DESC LIMIT ?', params).fetchall()
            if not rows:
                exhausted = True
                break
            for row in rows:
                scanned += 1
                cursor = row['rowid']
                record = json.loads(row['payload'])
                if matches_filter(record, filter_name):
                    records.append({**record, '_rowid': row['rowid']})
                if len(records) == limit:
                    break
            if len(records) < limit and len(rows) < 200:
                exhausted = True
                break
        return {'records': records, 'latest': json.loads(latest['payload']) if latest else None,
                'latest_question': {**json.loads(question['payload']), 'live_deadline': question['deadline']} if question else None,
                'selected': json.loads(selected['payload']) if selected else None,
                'latest_sequence': latest['rowid'] if latest else 0,
                'yes': sum(r.get('permission_label') == 'YES' for r in records),
                'no': sum(r.get('permission_label') == 'NO' for r in records),
                'next_before_rowid': None if exhausted else cursor}

    def export(self, kind: str, directory: str | Path | None = None,
               stop: threading.Event | None = None) -> dict[str, Any]:
        """DB의 일관된 스냅샷을 스트리밍해 새 파일로 저장한다. 기존 내보내기를 덮지 않는다."""
        if kind not in {'all_json', 'permission_jsonl', 'question_timing_jsonl', 'notification_timing_jsonl', 'helpfulness_jsonl'}:
            raise ValueError('내보내기 종류가 올바르지 않습니다.')
        folder = Path(directory or ROOT / 'runtime' / 'exports').resolve()
        if not folder.is_relative_to(ROOT):
            raise ValueError('JSON 출력은 proactive_v1 내부에만 저장합니다.')
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(KST).strftime('%Y%m%d_%H%M%S')
        suffix = '.json' if kind == 'all_json' else '.jsonl'
        path = folder / f'{self.path.stem}_{kind}_{stamp}_{uuid4().hex[:8]}{suffix}'
        temporary = path.with_suffix(path.suffix + '.tmp')
        snapshot = path.with_suffix('.snapshot.sqlite3')
        count = 0
        try:
            # 먼저 온라인 backup을 만든다. 느린 JSON 쓰기 동안 원본 DB의 읽기 잠금을 잡지 않는다.
            self._snapshot(snapshot, stop)
            with closing(sqlite3.connect(snapshot)) as connection, temporary.open('x', encoding='utf-8') as file:
                connection.row_factory = sqlite3.Row
                if kind == 'all_json':
                    file.write('[\n')
                for row in connection.execute('SELECT payload FROM decisions ORDER BY rowid'):
                    if stop and stop.is_set():
                        raise RuntimeError('내보내기를 취소했습니다.')
                    record = json.loads(row['payload'])
                    if kind not in ('all_json', 'permission_jsonl'):
                        target = kind.removesuffix('_jsonl')
                        expected = 'PERMISSION' if target == 'question_timing' else 'NOTIFICATION'
                        label = record.get(target + '_label')
                        if record.get('output_kind') != expected or record.get('delivery_status') != 'DELIVERED' or label not in ('YES', 'NO'):
                            continue
                        record.update(label=label, label_target=target, label_source=record.get(target + '_label_source'), rated_at=record.get(target + '_label_rated_at'))
                    elif kind == 'permission_jsonl':
                        if record.get('output_kind') != 'PERMISSION' or record.get('permission_label') not in {'YES', 'NO'}:
                            continue
                        record.update(label=record['permission_label'], label_target='permission',
                                      label_source=record.get('permission_label_source'))
                    elif count:
                        file.write(',\n')
                    file.write(json.dumps(record, ensure_ascii=False, allow_nan=False))
                    if kind != 'all_json':
                        file.write('\n')
                    count += 1
                if kind == 'all_json':
                    file.write('\n]\n')
            temporary.rename(path)
            return {'path': str(path), 'rows': count}
        finally:
            if temporary.exists():
                temporary.unlink()
            if snapshot.exists():
                snapshot.unlink()

    def _snapshot(self, path: Path, stop: threading.Event | None) -> None:
        """읽기 잠금을 짧은 페이지 단위로 풀며 일관된 임시 복사본을 만든다."""
        if not self.path.is_file():
            raise FileNotFoundError('저장 DB가 아직 없습니다.')
        source = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=.2)
        destination = sqlite3.connect(path)
        started = time.monotonic()
        def progress(status, remaining, total):
            if (stop and stop.is_set()) or time.monotonic() - started > 30:
                raise RuntimeError('DB 복사 대기를 중단했습니다.')
        try:
            source.backup(destination, pages=128, progress=progress, sleep=.01)
        finally:
            destination.close()
            source.close()


class HistoryWorker:
    """DB 조회/JSON 저장을 GUI thread 밖에서 수행하며 결과 큐도 한 개로 제한한다."""

    def __init__(self, history: DecisionHistory) -> None:
        self.history = history
        self.stop = threading.Event()
        self.results: Queue[dict[str, Any]] = Queue(maxsize=1)
        self.exports: Queue[str] = Queue(maxsize=1)
        self._lock = threading.Lock()
        self._query = {'filter_name': 'all', 'before_rowid': None, 'selected_id': None}
        self.thread = threading.Thread(target=self._run, name='ProactiveHistoryReader', daemon=True)
        self.thread.start()

    def query(self, **values: Any) -> None:
        with self._lock:
            self._query.update(values)

    def _run(self) -> None:
        export_result = None
        while not self.stop.is_set():
            try:
                kind = self.exports.get_nowait()
            except Empty:
                kind = None
            if kind:
                try:
                    export_result = self.history.export(kind, stop=self.stop)
                except Exception as exc:
                    export_result = {'error': type(exc).__name__}
            with self._lock:
                query = dict(self._query)
            try:
                result = self.history.read_page(**query)
            except FileNotFoundError:
                result = {'error': 'DB가 아직 없습니다. 센서 파이프라인을 먼저 실행하세요.'}
            except (sqlite3.Error, ValueError, TypeError) as exc:
                result = {'error': f'DB 조회 실패: {type(exc).__name__}'}
            result.update(query=query, export=export_result)
            if not self.results.full():
                self.results.put_nowait(result)
                export_result = None
            self.stop.wait(.5)

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=1)
