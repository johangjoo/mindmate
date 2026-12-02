"""Best-effort timing sync with a durable, credential-free per-account outbox."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4


class UsageRecorder:
    interval = 15

    def __init__(self, memory, character_id, *, directory=None, send=None):
        self.memory = memory
        self.character_id = character_id
        self.usage_id = str(uuid4())
        identity = hashlib.sha256((memory.base_url.rstrip('/') + '\n' + memory.user_id).encode()).hexdigest()
        root = Path(directory) if directory is not None else Path(__file__).resolve().parents[1] / 'outputs' / 'usage-outbox'
        self.directory = root / identity
        self.path = self.directory / (self.usage_id + '.json')
        self.send = send or self._send
        self.task = None
        self.wake = asyncio.Event()
        self.finished = False
        self.payload = None

    def start(self):
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.started_tick = time.monotonic()
        self.task = asyncio.create_task(self._run())

    def _snapshot(self, status='active', reason=None):
        return dict(character_id=self.character_id, started_at=self.started_at,
                    duration_seconds=round(max(0, time.monotonic() - self.started_tick), 3),
                    status=status, end_reason=reason)

    def finish(self, reason):
        # Capture before audio cleanup / transcript saving / extraction.
        if not self.finished:
            self.payload = self._snapshot('interrupted' if reason in ('error', 'cancelled') else 'completed', reason)
            self.finished = True
            self.wake.set()

    async def close(self):
        if self.task is not None:
            await self.task

    def _save(self, path, payload):
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload), encoding='utf-8')
        tmp.replace(path)

    def _send(self, usage_id, payload):
        url = self.memory.base_url.rstrip('/') + '/users/' + quote(self.memory.user_id, safe='') + '/usage-sessions/' + usage_id
        req = Request(url, data=json.dumps(payload).encode(), method='PUT',
                      headers={'Content-Type': 'application/json', 'X-API-Key': self.memory.api_key,
                               'User-Agent': 'MindmateRaspberryPi/1.0'})
        with urlopen(req, timeout=4) as response:
            if response.status != 200:
                raise RuntimeError('usage sync failed')

    def _sync(self, payload, recover=False):
        # Save latest checkpoint even if server/auth is unavailable. Never save credentials or transcripts.
        self._save(self.path, payload)
        files = [self.path]
        if recover:
            files += [p for p in sorted(self.directory.glob('*.json')) if p != self.path][:3]
        for path in files:
            try:
                data = payload if path == self.path else json.loads(path.read_text(encoding='utf-8'))
                if not isinstance(data, dict) or not {'status', 'started_at', 'duration_seconds', 'character_id'} <= data.keys():
                    continue
            except (OSError, ValueError):
                continue
            if path != self.path and data['status'] == 'active':
                # A previous process disappeared; only its last checkpoint is known.
                # Do not touch checkpoints of another still-running conversation/process.
                if time.time() - path.stat().st_mtime < 120:
                    continue
                data.update(status='interrupted', end_reason='connection_lost')
            try:
                self.send(path.stem, data)
            except Exception:
                print('[usage] 저장 대기 · 다음 연결에서 재전송')
                break
            # Keep active checkpoints locally in case of a power cut.
            if data['status'] != 'active':
                path.unlink(missing_ok=True)

    async def _run(self):
        while True:
            payload = self.payload if self.finished else self._snapshot()
            try:
                await asyncio.to_thread(self._sync, payload, not self.finished)
            except Exception:
                print('[usage] 사용시간 기록 실패')
            if self.finished and payload is self.payload:
                return
            if self.finished:
                continue
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=self.interval)
            except asyncio.TimeoutError:
                pass
