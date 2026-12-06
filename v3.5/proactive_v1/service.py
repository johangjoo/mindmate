"""기기 스레드, 음성 세션 및 자원의 공통 수명 주기."""
import json
from pathlib import Path
import threading
from typing import Callable
from uuid import uuid4

from .clock import utc
from .laptop import enable_device_dependencies
from .models import jsonable


PROJECT = Path(__file__).resolve().parents[1]


class ProactiveService:
    """V3.5 호스트가 구현한 센서·추론·판정 루프를 시작하고 함께 종료한다."""

    def _emit_voice(self, event: dict) -> None:
        if event.get('type') in ('voice_error', 'playback_error'):
            self.last_error = event.get('error')
        self.emit(event)

    def start(self, *, own_sensors: bool = True) -> None:
        if self._started or self._closed or not self.settings.enabled:
            return
        self._started = True
        # 실험 기본 차단 서명은 선택적 데이터다. 검사기는 실험 코드에 의존하지 않는다.
        enable_device_dependencies()
        # CPU 사람 검출이 많은 OpenCV worker를 점유하면 동시 VLM 추론이 늦어진다.
        # 센서/추론 thread를 시작하기 전에 프로세스 내 OpenCV 병렬성을 제한한다.
        import cv2
        cv2.setNumThreads(1)
        reference = PROJECT / self.settings.blocked_reference
        if self.settings.blocked_reference and reference.is_file():
            import numpy as np
            self.frames.guard.reference = np.asarray(json.loads(reference.read_text())['signature'], dtype=float)
        functions = [self._vlm_loop, self._decision_loop]
        if own_sensors:
            functions.append(self._sensor_loop)
        else:
            functions.append(self._voice_start)
        for function in functions:
            worker = threading.Thread(target=function, daemon=True, name='Proactive' + function.__name__)
            self._threads.append(worker)
            worker.start()

    def _voice_start(self) -> None:
        try:
            self.voice.connect()
        except Exception as exc:
            self.last_error = type(exc).__name__
            self.emit({'type': 'voice_unavailable', 'error': self.last_error})

    def handle_text(self, text: str) -> bool:
        """현재 질문에 연결된 콘솔 YES/NO만 소비한다. 일반 입력은 기존 본 앱으로 보낸다."""
        if self.stop.is_set():
            return False
        active = self.agent.permission.active()
        if active and active['state'] == 'AWAITING_RESPONSE' and self.voice.audio_ready():
            result = self.agent.handle_permission(active['probe_id'], text, response_id='console:' + uuid4().hex)
            if result.accepted and result.label.value != 'UNKNOWN':
                self.emit({'type': 'permission_response', **jsonable(result)})
                return True
        return False

    def submit_user_input(self, submit: Callable[[], None]) -> None:
        with self.dialogue_lock:
            self._user_at = utc(self.clock.now())
            submit()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.stop.set()
        self.worker.close()
        self.voice.close()
        for worker in self._threads:
            worker.join(timeout=5)
        if any(worker.is_alive() for worker in self._threads):
            # 원격 기억 조회가 늦게 끝나더라도 사용 중인 SQLite를 먼저 닫지 않는다.
            def finish():
                for worker in self._threads:
                    worker.join()
                self.store.close()
            threading.Thread(target=finish, daemon=True, name='ProactiveCleanup').start()
        else:
            self.store.close()
