from __future__ import annotations

import asyncio
import audioop
import queue
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd
from openwakeword.model import Model

try:
    from audio.device_resolver import resolve_compatible_device
except ModuleNotFoundError:
    from src.audio.device_resolver import resolve_compatible_device


class OpenWakeWordDetector:
    def __init__(
        self,
        model_paths: tuple[Path, ...],
        wake_phrases: tuple[str, ...],
        sample_rate: int = 16000,
        channels: int = 1,
        threshold: float = 0.45,
        patience: int = 2,
        debounce_seconds: float = 0.8,
        vad_threshold: float = 0.35,
        inference_framework: str = "onnx",
        input_device: int | str | None = None,
        on_recognition: Callable[[str, str], None] | None = None,
    ) -> None:
        if not model_paths:
            raise RuntimeError(
                "openWakeWord 커스텀 모델 경로가 비어 있습니다. "
                "settings/assistant_profile.json의 wake_model_paths를 설정해주세요."
            )

        missing = [path for path in model_paths if not path.exists()]
        if missing:
            raise RuntimeError(
                "openWakeWord 모델 파일이 없습니다: "
                + ", ".join(str(path) for path in missing)
            )

        self._wake_phrases = wake_phrases
        self._sample_rate = sample_rate
        self._channels = channels
        self._threshold = threshold
        self._patience_count = patience
        self._debounce_seconds = debounce_seconds
        self._on_recognition = on_recognition
        self._capture_sample_rate, self._input_device = choose_input_stream_settings(
            requested_device=input_device,
            requested_sample_rate=sample_rate,
            channels=channels,
        )
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=50)
        self._resample_state: tuple[bytes, int] | None = None
        self._model = Model(
            wakeword_models=[str(path) for path in model_paths],
            enable_speex_noise_suppression=True,
            vad_threshold=vad_threshold,
            inference_framework=inference_framework,
        )
        self._model_names = tuple(self._model.models.keys())
        self._thresholds = {name: threshold for name in self._model_names}
        self._patience = {name: patience for name in self._model_names}

    async def wait_for_wake_phrase(self) -> str:
        self._reset_runtime_state()

        with sd.RawInputStream(
            samplerate=self._capture_sample_rate,
            channels=self._channels,
            dtype="int16",
            blocksize=1280,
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

                scores = self._model.predict(
                    np.frombuffer(audio_bytes, dtype=np.int16),
                    patience=self._patience,
                    threshold=self._thresholds,
                    debounce_time=self._debounce_seconds,
                )

                if not scores:
                    continue

                best_label, best_score = max(scores.items(), key=lambda item: item[1])
                if self._on_recognition is not None and best_score >= max(0.05, self._threshold * 0.5):
                    self._on_recognition("score", f"{best_label}={best_score:.3f}")

                if best_score > 0:
                    return best_label

    def _on_audio(self, indata: bytes, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        if status:
            return

        try:
            self._queue.put_nowait(bytes(indata))
        except queue.Full:
            pass

    def _reset_runtime_state(self) -> None:
        self._resample_state = None
        self._model.reset()
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break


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
