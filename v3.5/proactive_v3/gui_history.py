"""최근 GUI 판정과 사용자의 평가를 로컬에 보관한다."""

from dataclasses import astuple, dataclass
import os
from pathlib import Path
import sqlite3


LIMIT = 100


def default_history_path(decision_policy: str = 'score_v3_5') -> Path:
    base = os.getenv('LOCALAPPDATA') or os.getenv('XDG_STATE_HOME')
    directory = {'score_v3': 'proactive_v3', 'score_v3_5': 'proactive_v3_5'}[decision_policy]
    return (Path(base) if base else Path.home() / '.local' / 'state') / 'MindMate' / directory / 'history.sqlite3'


@dataclass(frozen=True)
class Record:
    id: str
    timestamp: float
    source: str
    score: float | None
    attention: str
    level: str
    threshold: float
    passed: str
    outcome: str
    reason: str
    rating: str = ''
    captured_at: float | None = None


class HistoryStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=0.1)
        try:
            with self.db:
                self.db.execute('BEGIN IMMEDIATE')
                self.db.execute('''CREATE TABLE IF NOT EXISTS observations (
                    id TEXT PRIMARY KEY, timestamp REAL, source TEXT, score REAL,
                    attention TEXT, level TEXT, threshold REAL, passed TEXT, outcome TEXT,
                    reason TEXT, rating TEXT, captured_at REAL)''')
                columns = {row[1] for row in self.db.execute('PRAGMA table_info(observations)')}
                if 'captured_at' not in columns:
                    self.db.execute('ALTER TABLE observations ADD COLUMN captured_at REAL')
                    self.db.execute("UPDATE observations SET captured_at=timestamp WHERE source='모의'")
        except sqlite3.Error:
            self.db.close()
            raise

    def recent(self) -> list[Record]:
        rows = self.db.execute('SELECT * FROM observations ORDER BY rowid DESC LIMIT ?', (LIMIT,))
        return [Record(*row) for row in rows]

    def add(self, record: Record) -> None:
        with self.db:
            self.db.execute('INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', astuple(record))
            self.db.execute('DELETE FROM observations WHERE rowid NOT IN '
                            '(SELECT rowid FROM observations ORDER BY rowid DESC LIMIT ?)', (LIMIT,))

    def rate(self, record_id: str, rating: str) -> None:
        with self.db:
            updated = self.db.execute('UPDATE observations SET rating=? WHERE id=?', (rating, record_id))
            if updated.rowcount != 1:
                raise sqlite3.IntegrityError('저장된 기록을 찾을 수 없습니다.')

    def close(self) -> None:
        self.db.close()
