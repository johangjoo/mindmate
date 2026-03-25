from __future__ import annotations

import asyncio
import audioop
import queue
import time
from pathlib import Path
from typing import Callable

import numpy as np
import pvporcupine
import sounddevice as sd

try:
    from audio.device_resolver import resolve_compatible_device
except ModuleNotFoundError:
    from src.audio.device_resolver import resolve_compatible_device


class PorcupineWakeWordDetector:
    def __init__(
        self,
        access_key: str,
        wake_phrases: tuple[str, ...],
        builtin_keywords: tuple[str, ...] = (),
        keyword_paths: tuple[Path, ...] = (),
        model_path: Path | None = None,
        sensitivity: float = 0.6,
        debounce_seconds: float = 0.8,
        input_device: int | str | None = None,
        on_recognition: Callable[[str, str], None] | None = None,
    ) -> None:
        if not access_key.strip():
            raise RuntimeError("Picovoice AccessKey가 비어 있습니다.")
        if not builtin_keywords and not keyword_paths:
            raise RuntimeError(
                "Porcupine 호출어 설정이 비어 있습니다. "
                "wake_builtin_keywords 또는 wake_keyword_paths 중 하나는 필요합니다."
            )

        missing = [path for path in keyword_paths if not path.exists()]
        if missing:
            raise RuntimeError(
                "Porcupine keyword 파일이 없습니다: "
                + ", ".join(str(path) for path in missing)
            )
        if model_path is not None and not model_path.exists():
            raise RuntimeError(f"Porcupine 언어 모델 파일이 없습니다: {model_path}")

        count = len(keyword_paths) or len(builtin_keywords)
        create_kwargs: dict[str, object] = {
            "access_key": access_key,
            "sensitivities": [sensitivity] * count,
        }
        if keyword_paths:
            create_kwargs["keyword_paths"] = [str(path) for path in keyword_paths]
        else:
            create_kwargs["keywords"] = list(builtin_keywords)
        if model_path is not None:
            create_kwargs["model_path"] = str(model_path)

        self._porcupine = pvporcupine.create(**create_kwargs)
        self._sample_rate = int(self._porcupine.sample_rate)
        self._frame_length = int(self._porcupine.frame_length)
        self._channels = 1
        self._debounce_seconds = debounce_seconds
        self._on_recognition = on_recognition
        self._capture_sample_rate, self._input_device = choose_input_stream_settings(
            requested_device=input_device,
            requested_sample_rate=self._sample_rate,
            channels=self._channels,
        )
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=100)
        self._resample_state: tuple[bytes, int] | None = None
        self._pending_audio = bytearray()
        self._last_detection_at = 0.0
        self._labels = build_labels(
            wake_phrases=wake_phrases,
            builtin_keywords=builtin_keywords,
            keyword_paths=keyword_paths,
        )

    async def wait_for_wake_phrase(self) -> str:
        self._reset_runtime_state()

        blocksize = max(self._frame_length, 512)
        with sd.RawInputStream(
            samplerate=self._capture_sample_rate,
            channels=self._channels,
            dtype="int16",
            blocksize=blocksize,
            device=self._input_device,
            callback=self._on_audio,
        ):
            while True:
                audio_bytes = await asyncio.to_thread(self._queue.get)
                if self._capture_sample_rate != self._sample_rate:
                    audio_bytes, self._resample_state = audioop.ratecv(
                        audio_bytes,
                        2,
                        self._channels,
                        self._capture_sample_rate,
                        self._sample_rate,
                        self._resample_state,
                    )

                self._pending_audio.extend(audio_bytes)
                frame_bytes = self._frame_length * 2

                while len(self._pending_audio) >= frame_bytes:
                    pcm_bytes = bytes(self._pending_audio[:frame_bytes])
                    del self._pending_audio[:frame_bytes]
                    pcm = np.frombuffer(pcm_bytes, dtype=np.int16)
                    keyword_index = self._porcupine.process(pcm)
                    if keyword_index < 0:
                        continue

                    now = time.monotonic()
                    if now - self._last_detection_at < self._debounce_seconds:
                        continue
                    self._last_detection_at = now

                    label = self._labels[keyword_index]
                    if self._on_recognition is not None:
                        self._on_recognition("detect", label)
                    return label

    def close(self) -> None:
        if getattr(self, "_porcupine", None) is not None:
            self._porcupine.delete()

    def _on_audio(self, indata: bytes, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        if status:
            return
        try:
            self._queue.put_nowait(bytes(indata))
        except queue.Full:
            pass

    def _reset_runtime_state(self) -> None:
        self._resample_state = None
        self._pending_audio.clear()
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def build_labels(
    wake_phrases: tuple[str, ...],
    builtin_keywords: tuple[str, ...],
    keyword_paths: tuple[Path, ...],
) -> tuple[str, ...]:
    count = len(keyword_paths) or len(builtin_keywords)
    if wake_phrases and len(wake_phrases) == count:
        return wake_phrases
    if keyword_paths:
        return tuple(path.stem for path in keyword_paths)
    return builtin_keywords


def choose_input_stream_settings(
    requested_device: int | str | None,
    requested_sample_rate: int,
    channels: int,
) -> tuple[int, int | str | None]:
    common_capture_rates = [requested_sample_rate, 48000, 44100, 32000, 22050, 16000]
    unique_rates: list[int] = []

    for rate in common_capture_rates:
        if rate not in unique_rates:
            unique_rates.append(rate)

    for rate in unique_rates:
        candidate = resolve_compatible_device(
            requested_device,
            "input",
            samplerate=rate,
            channels=channels,
        )
        try:
            sd.check_input_settings(
                device=candidate,
                channels=channels,
                dtype="int16",
                samplerate=rate,
            )
            return rate, candidate
        except Exception:
            continue

    return requested_sample_rate, resolve_compatible_device(
        requested_device,
        "input",
        samplerate=requested_sample_rate,
        channels=channels,
    )
