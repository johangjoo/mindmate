"""Local append-only test journal. No image, audio, credential or DB storage."""
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class TestRecorder:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory is not None else Path(__file__).resolve().parents[1] / 'outputs' / 'test-runs'
        self.session_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:8]
        self.path = None
        self.pending = []
        self.error = ''
        self.count = 0

    def append(self, event, data):
        # Serialize a detached copy now so later UI edits cannot change queued records.
        row = dict(schema=1, event_id=str(uuid4()), session_id=self.session_id,
                   event=event, recorded_at=utc_now(), **copy.deepcopy(data))
        line = (json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode('utf-8')
        self.pending.append((event, line))
        return self.flush()

    def flush(self):
        try:
            if not self.pending:
                self.error = ''
                return True
            self.directory.mkdir(parents=True, exist_ok=True)
            if self.path is None:
                self.path = self.directory / (self.session_id + '.jsonl')
            while self.pending:
                event, line = self.pending[0]
                # Roll back a short/failed append before retrying. An event_id also
                # lets offline readers deduplicate after an uncertain disk failure.
                with self.path.open('a+b') as stream:
                    stream.seek(0, os.SEEK_END)
                    offset = stream.tell()
                    try:
                        if stream.write(line) != len(line):
                            raise OSError('short write')
                        stream.flush()
                        os.fsync(stream.fileno())
                    except OSError:
                        stream.seek(offset)
                        stream.truncate()
                        raise
                self.pending.pop(0)
                if event == 'result':
                    self.count += 1
            self.error = ''
            return True
        except OSError:
            self.error = '기록 저장 실패 · 저장 공간과 폴더 권한을 확인한 뒤 다시 저장해 주세요. 앱 종료 전 재시도가 필요합니다.'
            return False

    def snapshot(self):
        return dict(path=str(self.path) if self.path else None, session_id=self.session_id,
                    count=self.count, error=self.error, pending_count=len(self.pending))
