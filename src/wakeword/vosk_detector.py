from __future__ import annotations

import asyncio
import audioop
import json
import queue
import re
from pathlib import Path
from typing import Callable

import sounddevice as sd
from vosk import KaldiRecognizer, Model

try:
    from audio.device_resolver import resolve_compatible_device
except ModuleNotFoundError:
    from src.audio.device_resolver import resolve_compatible_device


class VoskWakeWordDetector:
    # 로컬 마이크 입력만으로 호출어를 감지하는 대기 모드 감지기입니다.
    # Realtime 연결 없이 동작하므로 평소 대기 상태 비용을 줄일 수 있습니다.
    def __init__(
        self,
        model_path: Path,
        wake_phrases: tuple[str, ...],
        sample_rate: int = 16000,
        channels: int = 1,
        input_device: int | str | None = None,
        on_recognition: Callable[[str, str], None] | None = None,
    ) -> None:
        if not model_path.exists():
            raise RuntimeError(
                f"웨이크워드 모델이 없습니다: {model_path}\n"
                "Vosk 한국어 모델을 다운로드한 뒤 경로를 맞춰주세요."
            )

        self._model = Model(str(model_path))
        self._wake_phrases = tuple(normalize_text(item) for item in wake_phrases)
        self._sample_rate = sample_rate
        self._channels = channels
        self._capture_sample_rate, self._input_device = choose_input_stream_settings(
            requested_device=input_device,
            requested_sample_rate=sample_rate,
            channels=channels,
        )
        self._grammar = json.dumps([*wake_phrases, "[unk]"], ensure_ascii=False)
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=50)
        self._on_recognition = on_recognition
        self._resample_state: tuple[bytes, int] | None = None

    async def wait_for_wake_phrase(self) -> str:
        self._reset_runtime_state()
        recognizer = KaldiRecognizer(self._model, self._sample_rate, self._grammar)

        with sd.RawInputStream(
            samplerate=self._capture_sample_rate,
            channels=self._channels,
            dtype="int16",
            blocksize=4000,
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

                if recognizer.AcceptWaveform(audio_bytes):
                    phrase = match_wake_phrase(
                        recognizer.Result(),
                        self._wake_phrases,
                        self._on_recognition,
                    )
                    if phrase:
                        return phrase
                else:
                    partial_result = recognizer.PartialResult()
                    if self._on_recognition is not None:
                        match_wake_phrase(
                            partial_result,
                            self._wake_phrases,
                            self._on_recognition,
                        )

    def _on_audio(self, indata: bytes, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        if status:
            return

        try:
            self._queue.put_nowait(bytes(indata))
        except queue.Full:
            pass

    def _reset_runtime_state(self) -> None:
        self._resample_state = None
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break


def match_wake_phrase(
    result_json: str,
    normalized_phrases: tuple[str, ...],
    on_recognition: Callable[[str, str], None] | None = None,
) -> str | None:
    try:
        payload = json.loads(result_json)
    except json.JSONDecodeError:
        return None

    raw_candidate = str(payload.get("text") or payload.get("partial") or "").strip()
    normalized_candidate = normalize_text(raw_candidate)

    if not normalized_candidate:
        return None

    if on_recognition is not None:
        kind = "final" if "text" in payload else "partial"
        on_recognition(kind, raw_candidate)

    is_partial = "partial" in payload and "text" not in payload

    for phrase in normalized_phrases:
        if is_match(normalized_candidate, phrase, is_partial=is_partial):
            return phrase

    return None


def is_match(candidate: str, phrase: str, is_partial: bool) -> bool:
    if not candidate or not phrase:
        return False

    if is_partial:
        return False

    if candidate == phrase:
        return True

    if phrase in candidate and len(candidate) <= len(phrase) + 2:
        return True

    return candidate.endswith(phrase) and len(candidate) <= len(phrase) + 2


def normalize_text(text: str) -> str:
    lowered = text.lower()
    return re.sub(r"[^0-9a-zA-Z가-힣]+", "", lowered)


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
