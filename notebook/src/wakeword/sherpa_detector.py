"""sherpa-onnx 스트리밍 ASR 기반 한국어 웨이크워드 감지기.

OpenWakeWordDetector와 동일한 인터페이스를 갖는다:
  - wait_for_wake_phrase() -> str
  - close()

감지 방식:
  - 16 kHz float32 오디오를 sherpa-onnx OnlineRecognizer 에 스트리밍
  - 인식된 텍스트에 wake_phrases 중 하나가 포함되면 감지로 판정
  - 엔드포인트(침묵) 도달 시 스트림 리셋
"""

from __future__ import annotations

import asyncio
import queue
import time
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SAMPLE_RATE = 16_000
CHUNK_SIZE  = 3_200   # 200 ms


class SherpaWakeWordDetector:
    def __init__(
        self,
        wake_phrases: tuple[str, ...],
        model_dir: Path | None,
        threshold: float = 1.0,
        debounce_seconds: float = 0.8,
        input_device: int | str | None = None,
        on_recognition: Callable[[str, str], None] | None = None,
    ) -> None:
        if not wake_phrases:
            raise RuntimeError("SherpaWakeWordDetector: wake_phrases 가 비어있습니다.")

        self._wake_phrases    = wake_phrases
        self._threshold       = threshold
        self._debounce        = debounce_seconds
        self._input_device    = None if input_device == "default" else input_device
        self._on_recognition  = on_recognition
        self._model_dir       = self._resolve_model_dir(model_dir)
        self._recognizer      = self._build_recognizer()
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)

    # ── public ────────────────────────────────────────────────────────────────

    async def wait_for_wake_phrase(self) -> str:
        """웨이크워드가 감지될 때까지 블록하고, 감지된 phrase 를 반환한다."""
        stream      = self._recognizer.create_stream()
        last_text   = ""
        _clear_queue(self._queue)

        print(
            f"[sherpa] 대기 중 | 키워드: {', '.join(self._wake_phrases)} "
            f"| device={self._input_device or 'default'}"
        )

        def _mic_cb(indata, frames, time_info, status):
            try:
                self._queue.put_nowait(indata[:, 0].copy().astype(np.float32))
            except queue.Full:
                pass

        with sd.InputStream(
            samplerate  = SAMPLE_RATE,
            channels    = 1,
            dtype       = "float32",
            blocksize   = CHUNK_SIZE,
            device      = self._input_device,
            callback    = _mic_cb,
        ):
            while True:
                try:
                    # A cancelled waiter must not leave an executor thread blocked
                    # forever after InputStream closes (systemd stop/restart).
                    samples = await asyncio.to_thread(self._queue.get, True, 0.5)
                except queue.Empty:
                    continue
                stream.accept_waveform(SAMPLE_RATE, samples)

                while self._recognizer.is_ready(stream):
                    self._recognizer.decode_stream(stream)

                text = self._recognizer.get_result(stream).strip()

                if text and text != last_text:
                    last_text = text
                    print(f"[sherpa] 인식중: {text}")

                matched = self._detect(text)
                if matched:
                    print(f"[sherpa] ✅ 감지: '{matched}' ← \"{text}\"")
                    if self._on_recognition:
                        self._on_recognition("detect", matched)
                    if self._debounce > 0:
                        await asyncio.sleep(self._debounce)
                    return matched

                if self._recognizer.is_endpoint(stream):
                    stream    = self._recognizer.create_stream()
                    last_text = ""

    def close(self) -> None:
        pass

    # ── private ───────────────────────────────────────────────────────────────

    def _detect(self, text: str) -> str | None:
        """wake_phrases 중 텍스트에 포함된 키워드를 반환한다. 없으면 None."""
        for phrase in self._wake_phrases:
            if _overlap_score(text, phrase) >= self._threshold:
                return phrase
        return None

    def _resolve_model_dir(self, model_dir: Path | None) -> Path:
        candidates = [
            model_dir,
            PROJECT_ROOT / "models" / "sherpa-onnx-streaming-zipformer-korean-2024-06-16",
        ]
        for c in candidates:
            if c and c.exists():
                return c
        raise RuntimeError(
            "sherpa-onnx 한국어 모델을 찾을 수 없습니다.\n"
            "  python tools/download_korean_model.py 를 실행해 모델을 다운로드하세요.\n"
            f"  탐색 경로: {[str(c) for c in candidates if c]}"
        )

    def _build_recognizer(self) -> "sherpa_onnx.OnlineRecognizer":
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise RuntimeError(
                "sherpa-onnx 가 설치되지 않았습니다.\n"
                "  pip install sherpa-onnx 로 설치하세요."
            ) from exc

        d = self._model_dir
        encoder = _pick(d, "encoder-epoch-99-avg-1.int8.onnx", "encoder-epoch-99-avg-1.onnx")
        decoder = _pick(d, "decoder-epoch-99-avg-1.int8.onnx", "decoder-epoch-99-avg-1.onnx")
        joiner  = _pick(d, "joiner-epoch-99-avg-1.int8.onnx",  "joiner-epoch-99-avg-1.onnx")
        tokens  = d / "tokens.txt"
        bpe     = d / "bpe.model"

        for p in (encoder, decoder, joiner, tokens):
            if not p.exists():
                raise RuntimeError(f"모델 파일 없음: {p}")

        bpe_vocab     = str(bpe) if bpe.exists() else ""
        modeling_unit = "bpe"    if bpe.exists() else "cjkchar"

        print(f"[sherpa] 모델 로딩: {d.name}  (tokenizer={modeling_unit})")
        recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens            = str(tokens),
            encoder           = str(encoder),
            decoder           = str(decoder),
            joiner            = str(joiner),
            num_threads       = 2,
            sample_rate       = SAMPLE_RATE,
            enable_endpoint_detection      = True,
            rule1_min_trailing_silence     = 1.2,
            rule2_min_trailing_silence     = 0.8,
            rule3_min_utterance_length     = 15.0,
            decoding_method   = "greedy_search",
            modeling_unit     = modeling_unit,
            bpe_vocab         = bpe_vocab,
            provider          = "cpu",
        )
        print("[sherpa] 모델 로딩 완료")
        return recognizer


# ── 유틸 ──────────────────────────────────────────────────────────────────────

def _overlap_score(text: str, wakeword: str) -> float:
    """text 에 wakeword 가 포함되면 1.0, 아니면 LCS 비율."""
    if not text or not wakeword:
        return 0.0
    if wakeword in text:
        return 1.0
    best, wl = 0, len(wakeword)
    for i in range(len(text)):
        for j in range(1, wl + 1):
            if text[i:i+j] == wakeword[:j]:
                best = max(best, j)
    return best / wl


def _pick(directory: Path, *filenames: str) -> Path:
    """우선순위대로 존재하는 첫 번째 파일 경로를 반환한다."""
    for name in filenames:
        p = directory / name
        if p.exists():
            return p
    return directory / filenames[0]   # 없으면 첫 번째 반환 (에러는 호출자에서 처리)


def _clear_queue(q: queue.Queue) -> None:
    while not q.empty():
        try:
            q.get_nowait()
        except queue.Empty:
            break
