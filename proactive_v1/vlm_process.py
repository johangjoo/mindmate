"""격리된 GPU 프로세스에 한 번에 이미지 하나만 전송한다."""
import base64
from dataclasses import asdict
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import threading
from uuid import uuid4

from .vlm_config import VLMSettings

ROOT = Path(__file__).resolve().parents[1]


class VLMWorkerError(RuntimeError):
    """모델 장애 종류만 전달한다. 서버 원문/인증 정보는 포함하지 않는다."""

    def __init__(self, code: str) -> None:
        self.code = code if isinstance(code, str) and code.replace('_', '').isalnum() and len(code) < 80 else 'worker_error'
        super().__init__(self.code)


class VLMProcess:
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

    def start(self) -> None:
        with self._lifecycle:
            if self._closed.is_set():
                raise RuntimeError('worker_closed')
            env = dict(os.environ)
            env['PYTHONUTF8'] = '1'
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            env['PYTHONPATH'] = str(ROOT / 'proactive_v1/runtime/vlm-deps')
            directory = ROOT / 'proactive_v1/runtime'
            directory.mkdir(parents=True, exist_ok=True)
            self._log = (directory / 'vlm-worker.log').open('a', encoding='utf-8')
            executable = str((ROOT / self.settings.python_executable).resolve())
            self.process = subprocess.Popen([executable, '-m', 'proactive_v1.vlm_worker', json.dumps(asdict(self.settings))],
                cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
                text=True, encoding='utf-8', bufsize=1, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self._reader = threading.Thread(target=self._read, args=(self.process,), daemon=True, name='VLMProtocol')
            self._reader.start()
        response = self._receive(self.settings.load_timeout_seconds)
        if response.get('type') != 'ready':
            raise VLMWorkerError(response.get('error', 'worker_not_ready'))
        self.metadata = response['metadata']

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

    def _infer(self, frame) -> dict:
        import cv2
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise ValueError('image_encode_failed')
        request_id = uuid4().hex
        with self._lifecycle:
            if self._closed.is_set() or self.process is None:
                raise RuntimeError('worker_closed')
            if self._writer is not None and self._writer.is_alive():
                raise RuntimeError('worker_busy')
            # worker가 stdin조차 읽지 못하는 장애에서도 전송이 timeout/close를 막지 않는다.
            payload = json.dumps({'id': request_id, 'image': base64.b64encode(encoded).decode('ascii')}) + '\n'
            self._writer = threading.Thread(target=self._write, args=(self.process, payload),
                                            daemon=True, name='VLMInput')
            self._writer.start()
        response = self._receive(self.settings.inference_timeout_seconds)
        if response.get('type') != 'result' or response.get('id') != request_id:
            raise VLMWorkerError(response.get('error', 'worker_mismatched_result'))
        return response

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
