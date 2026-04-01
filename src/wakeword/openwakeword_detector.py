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


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESOURCE_DIR = PROJECT_ROOT / "models" / "wakewords" / "openwakeword_resources"
MELSPEC_MODEL_PATH = RESOURCE_DIR / "melspectrogram.onnx"
EMBEDDING_MODEL_PATH = RESOURCE_DIR / "embedding_model.onnx"


class OpenWakeWordDetector:
    def __init__(
        self,
        wake_phrases: tuple[str, ...],
        model_paths: tuple[Path, ...],
        threshold: float = 0.6,
        debounce_seconds: float = 0.8,
        input_device: int | str | None = None,
        on_recognition: Callable[[str, str], None] | None = None,
    ) -> None:
        if not model_paths:
            raise RuntimeError("openWakeWord model paths are empty.")

        missing = [path for path in model_paths if not path.exists()]
        if missing:
            raise RuntimeError(
                "openWakeWord model files are missing: " + ", ".join(str(path) for path in missing)
            )

        for resource_path in (MELSPEC_MODEL_PATH, EMBEDDING_MODEL_PATH):
            if not resource_path.exists():
                raise RuntimeError(f"openWakeWord resource file is missing: {resource_path}")

        self._labels = build_labels(wake_phrases=wake_phrases, model_paths=model_paths)
        self._model_names = tuple(path.stem for path in model_paths)
        self._label_by_model = dict(zip(self._model_names, self._labels))
        self._thresholds = {model_name: threshold for model_name in self._model_names}
        self._model = Model(
            wakeword_models=[str(path) for path in model_paths],
            inference_framework="onnx",
            melspec_model_path=str(MELSPEC_MODEL_PATH),
            embedding_model_path=str(EMBEDDING_MODEL_PATH),
        )
        self._sample_rate = 16000
        self._frame_length = 1280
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

    async def wait_for_wake_phrase(self) -> str:
        self._reset_runtime_state()
        self._model.reset()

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
                    scores = self._model.predict(
                        pcm,
                        threshold=self._thresholds,
                        debounce_time=self._debounce_seconds,
                    )
                    detected_model = next(
                        (name for name, score in scores.items() if float(score) > 0.0),
                        None,
                    )
                    if detected_model is None:
                        continue

                    label = self._label_by_model.get(detected_model, detected_model)
                    if self._on_recognition is not None:
                        self._on_recognition("detect", label)
                    return label

    def close(self) -> None:
        return None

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


def build_labels(
    wake_phrases: tuple[str, ...],
    model_paths: tuple[Path, ...],
) -> tuple[str, ...]:
    if wake_phrases and len(wake_phrases) == len(model_paths):
        return wake_phrases
    return tuple(path.stem for path in model_paths)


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
