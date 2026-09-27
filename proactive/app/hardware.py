from __future__ import annotations

"""운영체제·보드별 카메라와 마이크 API를 격리하는 하드웨어 경계.

Raspberry Pi CSI 카메라를 지원할 때는 이 파일의 Protocol을 구현한 별도 backend를
추가하면 됩니다. devices.py나 판단 파이프라인을 수정할 필요가 없습니다.
"""

import os
from typing import Any, Callable, Protocol


AudioCallback = Callable[[Any], None]


class Camera(Protocol):
    """A camera opened by a hardware backend."""

    def is_open(self) -> bool: ...

    def read(self) -> tuple[bool, Any]: ...

    def close(self) -> None: ...


class Microphone(Protocol):
    """A running mono microphone stream."""

    @property
    def sample_rate(self) -> int: ...

    def close(self) -> None: ...


class HardwareBackend(Protocol):
    """Platform boundary used by the live sensor pipeline.

    A Raspberry Pi backend only needs to implement these three operations. The
    perception and decision pipeline remains independent of camera/audio APIs.
    """

    def open_camera(self, index: int) -> Camera: ...

    def open_microphone(
        self,
        index: int | None,
        sample_rate: int,
        block_seconds: float,
        on_samples: AudioCallback,
    ) -> Microphone: ...

    def list_devices(self) -> dict[str, Any]: ...


class OpenCVCamera:
    """OpenCV camera adapter used by the current desktop implementation."""

    def __init__(self, index: int):
        """기존과 동일하게 CAP_ANY로 운영체제가 백엔드를 선택하게 합니다."""
        import cv2

        self._capture = cv2.VideoCapture(index, cv2.CAP_ANY)

    def is_open(self) -> bool:
        return bool(self._capture.isOpened())

    def read(self) -> tuple[bool, Any]:
        return self._capture.read()

    def close(self) -> None:
        self._capture.release()


class SoundDeviceMicrophone:
    """sounddevice adapter preserving the existing sample-rate fallback."""

    def __init__(
        self,
        index: int | None,
        sample_rate: int,
        block_seconds: float,
        on_samples: AudioCallback,
    ):
        """요청 sample rate를 우선 사용하고 미지원 시 장치 기본값으로 대체합니다."""
        import sounddevice as sd

        actual_sample_rate = sample_rate
        try:
            sd.check_input_settings(device=index, channels=1, samplerate=actual_sample_rate)
        except Exception:
            selected = sd.query_devices(index, "input")
            actual_sample_rate = int(selected["default_samplerate"])

        def callback(indata, frames, callback_time, status):
            on_samples(indata.copy())

        self._sample_rate = actual_sample_rate
        self._stream = sd.InputStream(
            device=index,
            channels=1,
            samplerate=actual_sample_rate,
            blocksize=max(512, int(actual_sample_rate * block_seconds)),
            callback=callback,
        )
        try:
            self._stream.start()
        except BaseException:
            # 시작 실패나 Ctrl+C가 발생해도 이미 생성한 스트림은 해제한다.
            self._stream.close()
            raise

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    def close(self) -> None:
        try:
            self._stream.stop()
        finally:
            self._stream.close()


class DesktopHardwareBackend:
    """Current OpenCV + sounddevice backend.

    Despite the name, this backend can also serve a USB webcam and USB
    microphone on Linux. A PiCamera2 backend can be added without changing the
    live sensor pipeline.
    """

    def open_camera(self, index: int) -> Camera:
        return OpenCVCamera(index)

    def open_microphone(
        self,
        index: int | None,
        sample_rate: int,
        block_seconds: float,
        on_samples: AudioCallback,
    ) -> Microphone:
        return SoundDeviceMicrophone(index, sample_rate, block_seconds, on_samples)

    def list_devices(self) -> dict[str, Any]:
        """기존 --devices 출력과 동일한 dict 형식으로 장치 목록을 반환합니다."""
        result: dict[str, Any] = {
            "cameras": [],
            "microphones": [],
            "default_microphone": None,
            "errors": [],
        }
        try:
            os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
            camera = self.open_camera(0)
            if camera.is_open():
                result["cameras"].append(0)
            camera.close()
        except Exception as error:
            result["errors"].append(f"카메라 확인 실패: {error}")

        try:
            import sounddevice as sd

            devices = sd.query_devices()
            default_input = sd.default.device[0]
            result["default_microphone"] = (
                int(default_input) if default_input is not None and default_input >= 0 else None
            )
            result["microphones"] = [
                {
                    "index": index,
                    "name": item["name"],
                    "channels": int(item["max_input_channels"]),
                    "sample_rate": float(item["default_samplerate"]),
                    "default": index == default_input,
                }
                for index, item in enumerate(devices)
                if item["max_input_channels"] > 0
            ]
        except Exception as error:
            result["errors"].append(f"오디오 확인 실패: {error}")
        return result
