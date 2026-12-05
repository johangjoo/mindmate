"""카메라 전용 관측. GUI는 불변 스냅샷을 읽고 센서와 HTTP 호출은 별도 스레드가 담당한다."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Any
from uuid import uuid4

if __package__.startswith('mindmate.'):
    from ..proactive.app.hardware import OpenCVCamera
    from ..proactive_v1.frame_quality import QualityGuard
    from ..proactive_v1.vlm_process import VLMWorkerError
    from ..proactive_v2.remote_intent import RemoteVisualIntentProcess
    from ..proactive_v2.visual_intent import parse_intent
    from ..proactive_v2.visual_intent_process import B10FrameBuffer
else:
    from proactive.app.hardware import OpenCVCamera
    from proactive_v1.frame_quality import QualityGuard
    from proactive_v1.vlm_process import VLMWorkerError
    from proactive_v2.remote_intent import RemoteVisualIntentProcess
    from proactive_v2.visual_intent import parse_intent
    from proactive_v2.visual_intent_process import B10FrameBuffer


@dataclass(frozen=True, slots=True)
class SentFrame:
    timestamp: float
    jpeg: bytes
    ppm: bytes


@dataclass(frozen=True, slots=True)
class CameraObservation:
    id: str
    decided_at: float
    frames: tuple[SentFrame, ...]
    score: float
    attention: str
    past: str
    now: str
    reason: str
    quality_hold: str | None = None


@dataclass(frozen=True, slots=True)
class FailedObservation:
    id: str
    decided_at: float
    frames: tuple[SentFrame, ...]
    reason: str
    score: None = None
    attention: str = '평가 안 함'


@dataclass(frozen=True, slots=True)
class CameraSnapshot:
    """frames는 마지막 성공 판정과 묶인다. 첫 성공 전에는 최근 전송 프레임을 보여준다."""
    camera_status: str = '카메라 꺼짐'
    observation_status: str = '관측 대기'
    continuous: bool = False
    busy: bool = False
    preview: bytes | None = None
    frames: tuple[SentFrame, ...] = ()
    result: CameraObservation | None = None
    failed_observation: FailedObservation | None = None


def _thumbnail(image: Any, width: int, height: int) -> bytes:
    import cv2

    h, w = image.shape[:2]
    scale = min(1, width / w, height / h)
    if scale < 1:
        image = cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))),
                           interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    return f'P6\n{rgb.shape[1]} {rgb.shape[0]}\n255\n'.encode('ascii') + rgb.tobytes()


def _sent_frame(frame: dict) -> SentFrame:
    import cv2
    import numpy as np

    jpeg = frame['jpeg']
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('invalid_jpeg')
    return SentFrame(frame['timestamp'], jpeg, _thumbnail(image, 132, 90))


def _open_device(index: int | None) -> OpenCVCamera:
    try:
        import cv2
    except ImportError:
        if __package__.startswith('mindmate.'):
            from ..proactive_v1.laptop import enable_device_dependencies
        else:
            from proactive_v1.laptop import enable_device_dependencies
        enable_device_dependencies()
    if index is None:
        index = int(os.environ.get('MINDMATE_CAMERA_INDEX', '0'))
    if type(index) is not int or index < 0:
        raise ValueError('invalid_camera_index')
    return OpenCVCamera(index)


def _windows_camera_denied() -> bool:
    """열리지 않은 장치의 오류를 분류할 때만 Windows의 명시적인 거부를 확인한다."""
    try:
        import winreg
    except ImportError:
        return False
    webcam = r'SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam'
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for path in (webcam, webcam + r'\NonPackaged'):
            try:
                with winreg.OpenKey(root, path, 0, access) as key:
                    value, kind = winreg.QueryValueEx(key, 'Value')
                if kind == winreg.REG_SZ and value.casefold() == 'deny':
                    return True
            except OSError:
                continue
    return False


def _quality_guard() -> QualityGuard:
    import numpy as np

    guard = QualityGuard()
    reference = Path(__file__).resolve().parents[1] / 'experiments/activity_recognition/assets/camera_blocked_signature.json'
    if reference.is_file():
        guard.reference = np.asarray(json.loads(reference.read_text(encoding='utf-8'))['signature'], dtype=float)
    return guard


def _remote_error(code: str, decision_policy: str) -> str:
    if code == 'remote_unavailable':
        return 'GPU 미연결 · 서버 주소와 네트워크를 확인하세요'
    if code == 'remote_timeout':
        return 'GPU 응답 시간 초과 · 첫 모델 로드 중이면 완료 후 다시 관측하세요'
    if code == 'remote_policy_mismatch':
        return f'GPU 정책 불일치 · {decision_policy} 서버가 필요합니다'
    if code.startswith('remote_http_') and code[12:].isdigit():
        return f'GPU HTTP 오류 {code[12:]}'
    return 'GPU 응답 오류 · 요청과 응답 형식을 확인하세요'


def _model_error_reason(code: str) -> str:
    # 원격 오류 본문과 관측 원문을 로컬 평가 기록으로 복사하지 않는다.
    reasons = {
        'invalid_output: missing_score': '개입 적합도 점수 누락',
        'invalid_output: invalid_score': '개입 적합도 점수 오류 · 0~1 사이의 숫자가 필요합니다',
        'invalid_output: missing_attention': '주의 상태 누락',
        'invalid_output: invalid_attention': '주의 상태 값 오류',
        'invalid_output: invalid_enum': '활동 또는 판정 값 오류',
        'invalid_output: invalid_past': '과거 관측 설명 오류',
        'invalid_output: invalid_now': '현재 관측 설명 오류',
        'invalid_output: invalid_reason': '판정 근거 오류',
        'token_limit': '모델 출력 길이 제한 도달',
    }
    return reasons.get(code, '모델 응답 형식 오류')


class CameraObserver:
    def __init__(self, camera_index: int | None = None, *, decision_policy: str = 'score_v3') -> None:
        self._camera_index = camera_index
        self._decision_policy = decision_policy
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._state = CameraSnapshot()
        self._camera_running = False
        self._pending_once = False
        self._last_frame_time: float | None = None
        self._next_continuous = 0.
        self._session = 0

    def snapshot(self) -> CameraSnapshot:
        with self._lock:
            return self._state

    def start_camera(self) -> None:
        with self._lock:
            if self._closed.is_set() or self._camera_running:
                return
            self._camera_running = True
            self._session += 1
            self._last_frame_time = None
            self._state = replace(self._state, camera_status='카메라 여는 중', observation_status='관측 대기')
            threading.Thread(target=self._capture, daemon=True, name='V3Camera').start()

    def observe_once(self) -> None:
        self._request(continuous=False)

    def start_continuous(self) -> None:
        self._request(continuous=True)

    def _request(self, *, continuous: bool) -> None:
        with self._lock:
            if self._closed.is_set():
                return
            if not self._camera_running:
                self._state = replace(self._state, observation_status='먼저 카메라를 시작하세요')
                return
            if self._state.continuous or (not continuous and self._state.busy):
                return
            self._pending_once = not continuous
            self._next_continuous = 0.
            status = self._state.observation_status if self._state.busy else '프레임 수집 중 · 10초 구간'
            self._state = replace(self._state, continuous=continuous, observation_status=status)

    def stop_continuous(self) -> None:
        with self._lock:
            if not self._state.continuous:
                return
            status = '현재 관측 완료 후 중지' if self._state.busy else '연속 관측 중지'
            self._state = replace(self._state, continuous=False, observation_status=status)

    def close(self) -> None:
        with self._lock:
            self._closed.set()
            self._state = CameraSnapshot(camera_status='카메라 종료', observation_status='관측 종료')

    def _capture(self) -> None:
        device = None
        status = '카메라 열기 실패 · 장치 번호, 권한, 다른 앱의 사용 여부를 확인하세요'
        try:
            if self._closed.is_set():
                return
            device = _open_device(self._camera_index)
            if not device.is_open():
                if _windows_camera_denied():
                    raise PermissionError
                return
            guard = _quality_guard()
            buffer = B10FrameBuffer(10, sampling='uniform')
            status = '카메라 프레임 읽기 실패 · 장치 연결을 확인하세요'
            while not self._closed.is_set():
                ok, image = device.read()
                if not ok or image is None:
                    return
                now = datetime.now(timezone.utc)
                issues = guard.check(image, now.timestamp())
                buffer.publish(image, now, valid=not issues)
                preview = _thumbnail(image, 320, 180)
                with self._lock:
                    if self._closed.is_set():
                        return
                    label = '카메라 켜짐' if not issues else '카메라 영상 확인 필요 · 가림, 어두움 또는 정지'
                    self._state = replace(self._state, camera_status=label, preview=preview)
                if not issues:
                    self._schedule(buffer, now)
                self._closed.wait(.2)
        except PermissionError:
            status = '카메라 접근 권한 거부 · 운영체제 권한을 확인하세요'
        except ImportError:
            status = '카메라 라이브러리 로드 실패 · OpenCV 설치를 확인하세요'
        except ValueError:
            if device is None:
                status = '카메라 장치 번호 오류 · 0 이상의 정수가 필요합니다'
        except Exception:
            pass  # 장치 오류에 경로나 장치 식별자가 포함될 수 있다.
        finally:
            try:
                if device is not None:
                    device.close()
            finally:
                with self._lock:
                    self._camera_running = False
                    self._pending_once = False
                    self._session += 1
                    if not self._closed.is_set():
                        self._state = replace(self._state, camera_status=status, continuous=False,
                                              observation_status='프레임 수집 중단', preview=None)

    def _schedule(self, buffer: B10FrameBuffer, now: datetime) -> None:
        # 복사와 HTTP 호출 동안 Tk의 snapshot()이 장시간 블록되지 않게 한다.
        with self._lock:
            if self._state.busy or not (self._pending_once or self._state.continuous):
                return
            if self._state.continuous and time.monotonic() < self._next_continuous:
                return
        frames = buffer.latest(now)
        if frames is None:
            return
        with self._lock:
            if self._closed.is_set() or not (self._pending_once or self._state.continuous):
                return
            timestamp = frames[-1]['timestamp']
            if timestamp == self._last_frame_time:
                return
            self._last_frame_time = timestamp
            self._pending_once = False
            self._next_continuous = time.monotonic() + 3.
            self._state = replace(self._state, busy=True, observation_status='GPU 연결 중')
            threading.Thread(target=self._infer, args=(frames, self._session), daemon=True, name='V3Observation').start()

    def _infer(self, frames: list[dict], session: int) -> None:
        remote = None
        sent: tuple[SentFrame, ...] = ()
        result = None
        failed = None
        status = 'GPU 응답 오류 · 판정 형식을 확인하세요'
        stop = False

        def encoded(items: list[dict]) -> None:
            nonlocal sent
            sent = tuple(_sent_frame(item) for item in items)
            if tuple(f.timestamp for f in sent) != tuple(f['timestamp'] for f in frames):
                raise ValueError('frame_mismatch')
            with self._lock:
                if self._closed.is_set() or self._session != session:
                    raise VLMWorkerError('worker_closed')
                shown = self._state.result.frames if self._state.result is not None else sent
                self._state = replace(self._state, frames=shown, observation_status='GPU 판정 중')

        try:
            with self._lock:
                if self._closed.is_set() or self._session != session:
                    return
            url = os.environ.get('MINDMATE_VLM_SERVER_URL', '').strip()
            token = os.environ.get('MINDMATE_VLM_SERVER_TOKEN', '').strip()
            if not url or not token:
                status = 'GPU 미설정 · MINDMATE_VLM_SERVER_URL 및 MINDMATE_VLM_SERVER_TOKEN 필요'
                stop = True
                return
            try:
                remote = RemoteVisualIntentProcess(url, token, decision_policy=self._decision_policy, timeout=60)
            except ValueError:
                status = 'GPU 연결 설정 오류 · 주소와 인증 설정을 확인하세요'
                stop = True
                return
            remote.start()
            if self._closed.is_set():
                return
            reply = remote.infer(frames, on_encoded_frames=encoded)
            raw = reply.get('raw')
            if len(sent) != 3 or not isinstance(raw, str):
                return
            parsed = parse_intent(raw, decision_policy=self._decision_policy)
            error = 'token_limit' if reply.get('hit_token_limit') else reply.get('error') or parsed.error
            if error:
                # 원격 worker 자체가 실패하면 raw가 비고 예외명만 온다. 모델 관측으로 세지 않는다.
                if raw or error == 'token_limit' or str(error).startswith('invalid_output:'):
                    reason = _model_error_reason(str(error))
                    failed = FailedObservation(uuid4().hex, time.time(), sent, reason)
                    status = 'GPU 응답 오류 · ' + reason
                return
            if parsed.observation is None or parsed.score is None or parsed.attention is None:
                return
            quality_hold = '관측 설명 길이 오류' if 'length_contract' in parsed.issues else None
            result = CameraObservation(uuid4().hex, time.time(), sent, parsed.score, parsed.attention,
                                       parsed.observation.past, parsed.observation.now, parsed.reason, quality_hold)
            status = '관측 완료'
        except VLMWorkerError as exc:
            status = _remote_error(exc.code, self._decision_policy)
            stop = True
        except Exception:
            pass
        finally:
            if remote is not None:
                remote.close()
            with self._lock:
                if not self._closed.is_set():
                    self._state = replace(self._state, busy=False)
                    if self._session == session:
                        if result is not None:
                            self._state = replace(self._state, result=result, frames=result.frames)
                        if failed is not None:
                            self._state = replace(self._state, failed_observation=failed)
                        self._state = replace(self._state, observation_status=status,
                                              continuous=self._state.continuous and not stop)
