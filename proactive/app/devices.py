from __future__ import annotations

"""하드웨어 프레임과 모델 출력을 시간순 Observation 스트림으로 조립합니다."""

import queue
import time
from contextlib import ExitStack
from datetime import datetime
from typing import Any, Callable, Iterator

from .hardware import DesktopHardwareBackend, HardwareBackend
from .models import AudioObservation, Observation
from .perception import AudioPerceptor, VisualPerceptor


class SensorSource:
    """Turns platform-specific camera and microphone input into observations."""

    def __init__(
        self,
        settings: dict[str, Any],
        *,
        hardware: HardwareBackend | None = None,
        visual: VisualPerceptor | None = None,
        audio: AudioPerceptor | None = None,
        clock: Callable[[], datetime] = datetime.now,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.settings = settings
        self.hardware = hardware or DesktopHardwareBackend()
        self.visual = visual or VisualPerceptor(settings)
        self.audio = audio or AudioPerceptor(settings)
        self.clock = clock
        self.sleep = sleep
        self.audio_queue: queue.Queue[Any] = queue.Queue(maxsize=4)
        self.last_audio = AudioObservation()

    def _accept_audio(self, samples: Any) -> None:
        """오디오 콜백을 막지 않고 최대 네 블록까지만 대기열에 보관합니다."""
        try:
            self.audio_queue.put_nowait(samples)
        except queue.Full:
            # Preserve real-time behavior: stale audio is preferable to blocking
            # the device callback and accumulating latency.
            pass

    def stream(self) -> Iterator[tuple[Observation, Any]]:
        """카메라가 끝날 때까지 (Observation, 원본 프레임)을 생성합니다.

        정상 종료·오류·Ctrl+C 모두 ExitStack에서 열린 장치를 닫습니다.
        UI가 필요 없는 Pi 코드에서는 Observation만 사용하고 frame은 무시할 수 있습니다.
        """
        with ExitStack() as resources:
            camera = self.hardware.open_camera(self.settings["camera_index"])
            resources.callback(camera.close)
            if not camera.is_open():
                raise RuntimeError("카메라를 열 수 없습니다. --devices로 장치 번호를 확인하세요.")

            try:
                microphone = self.hardware.open_microphone(
                    self.settings["microphone_index"],
                    self.settings["audio_sample_rate"],
                    self.settings["audio_block_seconds"],
                    self._accept_audio,
                )
            except Exception as error:
                raise RuntimeError(f"마이크 장치를 열 수 없습니다: {error}") from error
            resources.callback(microphone.close)

            frame_index = 0
            while True:
                ok, frame = camera.read()
                if not ok:
                    break
                visual = self.visual.observe(frame, frame_index)
                try:
                    samples = self.audio_queue.get_nowait()
                    audio = self.audio.observe(samples, microphone.sample_rate)
                    self.last_audio = audio
                except queue.Empty:
                    # Keep the last 0.5-second audio result between video frames.
                    # Resetting it would artificially lower voice probabilities.
                    audio = self.last_audio
                observation = Observation(
                    self.clock(),
                    visual,
                    audio,
                    "live",
                    {"camera": "ok", "microphone": "ok"},
                )
                yield observation, frame
                frame_index += 1
                self.sleep(max(0.0, 1 / self.settings["video_fps"]))


def list_devices(hardware: HardwareBackend | None = None) -> dict[str, Any]:
    """주입한 플랫폼 백엔드 또는 기본 데스크톱 백엔드의 장치를 조회합니다."""
    return (hardware or DesktopHardwareBackend()).list_devices()
