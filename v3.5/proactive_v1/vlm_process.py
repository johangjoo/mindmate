"""GPU 워커의 JSONL 입출력, 요청 잠금 및 프로세스 종료를 관리한다."""
import json
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import threading

from .vlm_config import VLMSettings


ROOT = Path(__file__).resolve().parents[1]


class VLMWorkerError(RuntimeError):
    """모델 장애 종류만 전달한다. 서버 원문/인증 정보는 포함하지 않는다."""

    def __init__(self, code: str) -> None:
        self.code = code if isinstance(code, str) and code.replace('_', '').isalnum() and len(code) < 80 else 'worker_error'
        super().__init__(self.code)


class VLMProcess:
    """하위 워커는 start와 _infer로 자체 요청 형식을 구현한다."""

    def __init__(self, settings: VLMSettings) -> None:
        self.settings = settings
        self.process = None
        self._reader = None
        self._writer = None
        self._messages = Queue(maxsize=2)
        self._log = None
        self.metadata = None
        self._closed = threading.Event()
        self._lifecycle = threading.Lock()
        self._inference = threading.Lock()

    def _read(self, process) -> None:
        try:
            while not self._closed.is_set():
                line = process.stdout.readline(65537)
                if not line:
                    self._messages.put_nowait({'type': 'fatal', 'error': 'worker_eof'})
                    return
                if len(line) > 65536:
                    raise ValueError('protocol_size')
                self._messages.put_nowait(json.loads(line))
        except (ValueError, OSError, Full):
            try:
                self._messages.put_nowait({'type': 'fatal', 'error': 'worker_protocol'})
            except Full:
                pass

    def _receive(self, timeout: float) -> dict:
        try:
            return self._messages.get(timeout=timeout)
        except Empty:
            self.close()
            raise TimeoutError('vlm_worker_timeout') from None

    def infer(self, frame) -> dict:
        if not self._inference.acquire(blocking=False):
            raise RuntimeError('worker_busy')
        try:
            return self._infer(frame)
        finally:
            self._inference.release()

    def _write(self, process, payload: str) -> None:
        try:
            process.stdin.write(payload)
            process.stdin.flush()
        except (OSError, ValueError):
            try:
                self._messages.put_nowait({'type': 'fatal', 'error': 'worker_write_failed'})
            except Full:
                pass

    def close(self) -> None:
        with self._lifecycle:
            self._closed.set()
            process, self.process = self.process, None
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                for stream in (process.stdin, process.stdout):
                    if stream:
                        stream.close()
            if self._log:
                self._log.close()
                self._log = None
            try:
                self._messages.put_nowait({'type': 'fatal', 'error': 'worker_closed'})
            except Full:
                pass
