"""노트북 장치 어댑터. 팀원의 인식 코드는 바꾸지 않고 경량 관측만 제공한다."""

from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any, Callable

from .models import SensorSnapshot
from .perception import VisualObserver, acoustic_kind, motion_rate


def observed_people(face_count: int) -> int | None:
    """얼굴 수는 보이는 사람 수의 하한이다. 미검출은 부재가 아니라 알 수 없음이다."""
    return face_count if face_count > 0 else None


def audio_snapshot(timestamp: datetime, *, vad_active: bool | None, rms: float, available: bool) -> SensorSnapshot:
    """VAD와 RMS를 합치지 않는다. 재생 중/입력 중단 관측은 두 값 모두 UNKNOWN이다."""
    return SensorSnapshot(timestamp, speech_activity=vad_active if available else None,
                          sound_rms=rms if available else None, audio_available=available)


class AudioMailbox:
    """오디오 callback은 배열 복사와 큐 삽입만 한다. 밀리면 오래된 원본을 버린다."""

    def __init__(self, max_blocks: int = 20) -> None:
        self._blocks: deque[tuple[Any, datetime]] = deque(maxlen=max_blocks)
        self._gap = False
        self._lock = threading.Lock()

    def push(self, samples: Any, timestamp: datetime, bad: bool) -> None:
        with self._lock:
            self._gap |= bad or len(self._blocks) == self._blocks.maxlen
            if not bad:
                self._blocks.append((samples, timestamp))

    def drain(self) -> tuple[list[tuple[Any, datetime]], bool]:
        with self._lock:
            result, gap = list(self._blocks), self._gap
            self._blocks.clear()
            self._gap = False
            return result, gap


def pcm24(samples: Any, sample_rate: int) -> bytes:
    """단일 채널 float 배열을 Realtime 계약인 24kHz little-endian PCM16으로 바꾼다.

    장치가 24kHz를 지원하면 변환만 한다. 다른 주파수의 짧은 블록은 선형 보간한다.
    녹음 파일을 만들지 않으며 변환된 바이트는 전송 이후 버린다.
    """
    import numpy as np
    waveform = np.asarray(samples, dtype=np.float32).reshape(-1)
    if not waveform.size or not np.isfinite(waveform).all():
        raise ValueError("비어 있거나 유한하지 않은 마이크 표본입니다.")
    if sample_rate != 24000:
        count = max(1, round(waveform.size * 24000 / sample_rate))
        waveform = np.interp(np.arange(count) * sample_rate / 24000, np.arange(waveform.size), waveform)
    return (np.clip(waveform, -1, 1) * 32767).astype('<i2').tobytes()


class LaptopSensors:
    """기본 웹캠과 OS 기본 마이크를 연다. 영상·음성은 한정된 RAM에만 존재한다."""

    def __init__(self, settings: Any, frame_sink: Callable[[Any, datetime], None] | None = None) -> None:
        import cv2
        import sounddevice as sd
        from proactive.app.hardware import OpenCVCamera

        self.settings = settings
        self.frame_sink = frame_sink
        self.mailbox = AudioMailbox()
        self.previous_gray = None
        self.previous_frame_at = None
        self.last_audio_at = None
        self.visual = VisualObserver()
        from .pose_context import PoseContext
        self.pose_context = PoseContext(dwell_seconds=getattr(settings, "pose_dwell_seconds", 2.0))
        self.last_pose_at = None
        self.pose = self.sound = None
        self.semantic_status = {}
        if getattr(settings, 'semantic_models', True):
            from .semantic import PoseObserver, SoundObserver
            for name, factory in (('pose', PoseObserver), ('sound', SoundObserver)):
                try:
                    setattr(self, name, factory())
                    self.semantic_status[name] = 'ready'
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    self.semantic_status[name] = f'unavailable: {type(error).__name__}'
        self.preview_frame = None
        self.camera = OpenCVCamera(settings.camera_index)
        self.microphone = None
        try:
            if not self.camera.is_open():
                raise RuntimeError("카메라를 열 수 없습니다. Windows 카메라 권한과 camera_index를 확인하세요.")
            self.face_detector = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / 'haarcascade_frontalface_default.xml'))
            if self.face_detector.empty():
                raise RuntimeError("OpenCV 기본 얼굴 분류기를 찾지 못했습니다.")
            self.sample_rate = 24000
            try:
                sd.check_input_settings(device=settings.microphone_index, channels=1, samplerate=self.sample_rate)
            except sd.PortAudioError:
                self.sample_rate = int(sd.query_devices(settings.microphone_index, 'input')['default_samplerate'])

            def receive(data, frames, timing, status):
                self.mailbox.push(data.copy(), datetime.now(timezone.utc), bool(status))

            self.microphone = sd.InputStream(device=settings.microphone_index, channels=1,
                samplerate=self.sample_rate, dtype='float32',
                blocksize=round(self.sample_rate * settings.audio_block_seconds), callback=receive)
            self.microphone.start()
        except BaseException:
            self.close()
            raise

    def read(self, voice: Any | None = None) -> tuple[list[SensorSnapshot], dict[str, Any]]:
        """영상과 최근 오디오를 같은 시간축으로 반환한다. 과거 큐를 최신 데이터로 꾸미지 않는다.

        VAD와 RMS를 별개로 전달하고 큰 소리 여부는 FeatureExtractor/규칙에서 계산한다.
        원격 VAD가 준비되지 않았거나 재생 중이거나 입력이 끊기면 audio_available=False다.
        """
        import cv2
        import numpy as np
        ok, frame = self.camera.read()
        captured_at = datetime.now(timezone.utc)
        # 미리보기 테두리를 그리기 전 원본을 공유한다. 소비자는 카메라를 다시 열지 않는다.
        if self.frame_sink is not None:
            self.frame_sink(frame if ok else None, captured_at)
        snapshots = []
        diagnostic: dict[str, Any] = {'camera_open': ok, 'visible_faces': None, 'audio_blocks': 0,
                                      'rms': None, 'audio_gap': False}
        if ok and frame is not None:
            gray = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (320, 240))
            faces = self.face_detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
            self.preview_frame = cv2.cvtColor(cv2.resize(frame, (320, 240)), cv2.COLOR_BGR2RGB)
            for x, y, width, height in faces:
                cv2.rectangle(self.preview_frame, (x, y), (x + width, y + height), (0, 220, 0), 2)
            people = observed_people(len(faces))
            bodies, objects = self.visual.observe(cv2.resize(frame, (320, 240)))
            people = observed_people(max(len(faces), len(bodies)))
            source = 'body' if bodies else 'face' if len(faces) else 'unknown'
            posture = None
            pose_values = {}
            if people is not None and people > 1:
                pose_values = self.pose_context.observe(None, captured_at)
            due = self.last_pose_at is None or (captured_at-self.last_pose_at).total_seconds() >= getattr(self.settings, "pose_interval_seconds", .5)
            if self.pose is not None and due:
                self.last_pose_at = captured_at
                try:
                    pose_present, posture = self.pose.observe(cv2.cvtColor(cv2.resize(frame, (320, 240)), cv2.COLOR_BGR2RGB))
                    if pose_present:
                        people = max(people or 0, 1)
                        source = 'body+pose' if bodies else 'pose'
                    pose_values = self.pose_context.observe(self.pose.last_points, captured_at, person_count=people, posture=posture)
                except (ValueError, RuntimeError):
                    self.semantic_status['pose'] = 'inference_error'
                    pose_values = self.pose_context.observe(None, captured_at)
            for x, y, width, height in bodies:
                cv2.rectangle(self.preview_frame, (x, y), (x + width, y + height), (255, 180, 0), 2)
            motion = None if self.previous_gray is None else motion_rate(
                float(np.mean(cv2.absdiff(gray, self.previous_gray)) / 255),
                (captured_at-self.previous_frame_at).total_seconds())
            self.previous_gray = gray
            self.previous_frame_at = captured_at
            # 미검출을 부재로 단정하지 않는다. 영상 변화 관측은 얼굴 유무와 독립이다.
            snapshots.append(SensorSnapshot(captured_at, person_count=people, motion_score=motion,
                                            objects=objects, presence_source=source, camera_available=True, **pose_values))
            diagnostic['visible_faces'] = len(faces)
            diagnostic.update(visible_bodies=len(bodies), objects=objects, visual_backend=self.visual.backend,
                              semantic_status=self.semantic_status, posture=posture)
        else:
            self.pose_context.reset()
            self.preview_frame = None
            self.previous_gray = None
            snapshots.append(SensorSnapshot(captured_at, camera_available=False))
        packets, gap = self.mailbox.drain()
        diagnostic.update(audio_blocks=len(packets), audio_gap=gap)
        if gap:
            if self.sound:
                self.sound.reset()
            if voice:
                voice.reset_input()
            snapshots.append(SensorSnapshot(datetime.now(timezone.utc), audio_available=False))
        else:
            for samples, timestamp in packets:
                self.last_audio_at = timestamp
                age = (datetime.now(timezone.utc) - timestamp).total_seconds()
                if age > self.settings.audio_max_age_seconds:
                    if self.sound:
                        self.sound.reset()
                    snapshots.append(SensorSnapshot(timestamp, audio_available=False))
                    continue
                rms = float(np.sqrt(np.mean(samples * samples)))
                diagnostic['rms'] = rms
                available = voice is not None and voice.audio_ready(timestamp)
                if available:
                    voice.send_audio(pcm24(samples, self.sample_rate), timestamp)
                vad = voice.speech_active() if available else None
                event = None
                if self.sound:
                    if available:
                        try:
                            event = self.sound.observe(samples, self.sample_rate)
                        except (ValueError, RuntimeError):
                            self.sound.reset()
                            self.semantic_status['sound'] = 'inference_error'
                            event = ('unknown', None)
                    else:
                        self.sound.reset()
                snapshots.append(replace(audio_snapshot(timestamp, vad_active=vad, rms=rms, available=available),
                                         sound_kind=acoustic_kind(samples, vad),
                                         sound_event=event[0] if event else None,
                                         sound_event_score=event[1] if event else None))
            if not packets and (self.last_audio_at is None or
                    (datetime.now(timezone.utc)-self.last_audio_at).total_seconds() > self.settings.audio_max_age_seconds):
                if self.sound:
                    self.sound.reset()
                snapshots.append(SensorSnapshot(datetime.now(timezone.utc), audio_available=False))
        snapshots.sort(key=lambda snapshot: snapshot.timestamp)
        return snapshots, diagnostic

    def close(self) -> None:
        """초기화 일부 실패에서도 이미 연 장치를 반환한다."""
        try:
            if self.microphone is not None:
                try:
                    self.microphone.stop()
                finally:
                    self.microphone.close()
                self.microphone = None
        finally:
            self.camera.close()
            if self.pose is not None:
                self.pose.close()
