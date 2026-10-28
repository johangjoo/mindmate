"""GPU 없이 subprocess 프로토콜의 장애/타임아웃을 검증한다."""
from dataclasses import replace
from io import StringIO
from unittest.mock import Mock, patch
import threading
from types import SimpleNamespace
import pytest

from proactive_v1.vlm_process import VLMProcess
from proactive_v1.vlm_config import VLMSettings


def test_worker_start_failure_is_reported_and_process_is_reaped():
    process = Mock(stdout=StringIO('{"type":"fatal","error":"OutOfMemoryError"}\n'), stdin=StringIO())
    process.poll.return_value = None
    with patch('proactive_v1.vlm_process.subprocess.Popen', return_value=process):
        worker = VLMProcess(VLMSettings())
        with pytest.raises(RuntimeError, match='OutOfMemoryError'):
            worker.start()
        worker.close()
    process.terminate.assert_called_once()
    process.wait.assert_called()


def test_worker_eof_does_not_wait_forever():
    process = Mock(stdout=StringIO(''), stdin=StringIO())
    process.poll.return_value = None
    with patch('proactive_v1.vlm_process.subprocess.Popen', return_value=process):
        worker = VLMProcess(replace(VLMSettings(), load_timeout_seconds=.1))
        with pytest.raises(RuntimeError, match='worker_eof'):
            worker.start()
        worker.close()


def test_timeout_kills_process_and_clears_running_state():
    worker = VLMProcess(VLMSettings())
    process = Mock()
    process.poll.return_value = None
    worker.process = process
    with pytest.raises(TimeoutError):
        worker._receive(.01)
    assert worker.process is None
    process.terminate.assert_called_once()


def test_worker_not_reading_stdin_cannot_block_timeout_or_shutdown():
    release = threading.Event()
    process = Mock()
    process.poll.return_value = None
    process.stdin.write.side_effect = lambda text: release.wait(2)
    process.terminate.side_effect = release.set
    worker = VLMProcess(replace(VLMSettings(), inference_timeout_seconds=.05))
    worker.process = process
    failures = []
    def run():
        try:
            worker.infer(object())
        except Exception as exc:
            failures.append(exc)
    cv = SimpleNamespace(imencode=lambda *args: (True, b'jpeg'), IMWRITE_JPEG_QUALITY=1)
    with patch.dict('sys.modules', {'cv2': cv}):
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            thread.join(.5)
            assert not thread.is_alive()
            assert isinstance(failures[0], TimeoutError)
        finally:
            release.set()
            thread.join(3)
            worker.close()
