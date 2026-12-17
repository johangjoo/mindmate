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
import math
import os
import queue
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np
import sounddevice as sd

from . import ZIPFORMER_174M
from .phrases import compact_phrase

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SAMPLE_RATE = 16_000
CHUNK_SIZE  = 3_200   # 200 ms
_ACTIVITY_POWER = 10 ** (-45 / 10)  # RMS -45 dBFS
_RECENT_BLOCKS = SAMPLE_RATE // CHUNK_SIZE  # one second
_MAX_BLOCKS = 15 * SAMPLE_RATE // CHUNK_SIZE
Monitor = Callable[[int, str, str | None, bool, int], None]


class SherpaWakeWordDetector:
    def __init__(
        self,
        wake_phrases: tuple[str, ...],
        model_dir: Path | None,
        threshold: float = 1.0,
        debounce_seconds: float = 0.8,
        input_device: int | str | None = None,
        on_recognition: Callable[[str, str], None] | None = None,
        *,
        prefer_name: bool = False,
    ) -> None:
        if not wake_phrases:
            raise RuntimeError("SherpaWakeWordDetector: wake_phrases 가 비어있습니다.")

        self._wake_phrases    = self._validate_phrases(wake_phrases)
        self._phrase_lock    = threading.Lock()
        self._phrase_generation = 0
        self._threshold       = threshold
        self._debounce        = debounce_seconds
        self._input_device    = None if input_device == "default" else input_device
        self._on_recognition  = on_recognition
        self._on_partial: Callable[[str], None] | None = None
        self._monitor: Monitor | None = None
        self._prefer_name     = prefer_name
        self._can_bias        = False
        self._model_dir       = self._resolve_model_dir(model_dir)
        self._is_174m         = self._model_dir.name == ZIPFORMER_174M
        self.model_label      = "Zipformer 174M" if self._is_174m else "Zipformer 2024"
        self._recognizer      = self._build_recognizer()
        self._queue: queue.Queue[tuple[int, np.ndarray, int]] = queue.Queue(maxsize=200)

    # ── public ────────────────────────────────────────────────────────────────

    def set_partial_listener(self, callback: Callable[[str], None] | None) -> None:
        """Mirror changed ASR hypotheses on the listener loop without suppressing wake."""
        self._on_partial = callback

    def set_monitor(self, callback: Monitor | None) -> None:
        """Report each block on the event loop instead of starting a conversation."""
        with self._phrase_lock:
            if self._monitor is not callback:
                self._monitor = callback
                self._phrase_generation += 1

    def set_wake_phrases(self, wake_phrases: tuple[str, ...]) -> bool:
        """Replace aliases without reopening the microphone or loading a model.

        The listening coroutine discards its old ASR stream, queued samples and
        pending debounce result before it can return a match for the new set.
        """
        phrases = self._validate_phrases(wake_phrases)
        with self._phrase_lock:
            if phrases == self._wake_phrases:
                return False
            self._wake_phrases = phrases
            self._phrase_generation += 1
        return True

    def _new_stream(self, phrases):
        # Never keep the last account's hotwords after a mobile name change.
        call = compact_phrase(phrases[0])
        if (self._can_bias and 3 <= len(call) <= 13 and call.endswith(("아", "야"))
                and all("가" <= c <= "힣" for c in call)):
            # Generated variants are for matching only. Boosting all of them
            # would invite false activations when similar words are spoken.
            try:
                return self._recognizer.create_stream(hotwords=call)
            except TypeError:
                self._can_bias = False
            except (ValueError, RuntimeError):
                # A name outside this recognizer's vocabulary may change later.
                pass
        return self._recognizer.create_stream()

    async def wait_for_wake_phrase(self) -> str:
        """웨이크워드가 감지될 때까지 블록하고, 감지된 phrase 를 반환한다."""
        last_text   = ""
        generation, phrases = self._phrase_snapshot()
        stream = self._new_stream(phrases)
        _clear_queue(self._queue)

        # The always-on Pi service writes stdout to the system journal.
        log_text = os.getenv("MINDMATE_PROFILE", "").strip().lower() != "pi"
        if log_text and getattr(self, "_monitor", None) is None:
            print(
                f"[sherpa] 대기 중 | 키워드: {', '.join(phrases)} "
                f"| device={self._input_device or 'default'}"
            )

        dropped = 0
        capture_generation = generation
        guard_onset = getattr(self, "_is_174m", False) and self._prefer_name
        recent = blocks = 0

        def _mic_cb(indata, frames, time_info, status):
            nonlocal dropped, capture_generation
            current = self._phrase_generation
            if current != capture_generation:
                capture_generation, dropped = current, 0
            if getattr(status, "input_overflow", False):
                dropped += 1
            try:
                self._queue.put_nowait((current, indata[:, 0].astype(np.float32), dropped))
                dropped = 0
            except queue.Full:
                dropped += 1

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
                    block = await asyncio.to_thread(self._queue.get, True, 0.5)
                except queue.Empty:
                    continue
                # Keep the first new block even when a read started before a switch.
                captured, samples, missed = block if isinstance(block, tuple) else (generation, block, 0)
                current = self._phrase_snapshot()
                if current[0] != generation:
                    generation, phrases = current
                    stream = self._new_stream(phrases)
                    last_text = ""
                    recent = blocks = 0
                    if not isinstance(block, tuple):
                        _clear_queue(self._queue)  # Untagged legacy inputs.
                if captured != generation:
                    continue
                stream.accept_waveform(SAMPLE_RATE, samples)

                while self._recognizer.is_ready(stream):
                    self._recognizer.decode_stream(stream)

                raw = self._recognizer.get_result(stream)
                text = raw.strip()
                monitor = self._monitor
                if monitor is None and text and text != last_text and self._phrase_snapshot()[0] == generation:
                    last_text = text
                    if getattr(self, "_on_partial", None) is not None:
                        self._on_partial(text)
                    elif log_text:
                        print(f"[sherpa] 인식중: {text}")

                endpoint = self._recognizer.is_endpoint(stream)
                if guard_onset:
                    # Sherpa may report trailing blanks before decoding the first
                    # syllable. Keep that audio in the same stream, without
                    # delaying a match or a completed nonempty utterance.
                    blocks += 1
                    recent = (_RECENT_BLOCKS if np.mean(samples * samples) >= _ACTIVITY_POWER
                              else max(0, recent - 1))
                    if endpoint and not text and recent and blocks < _MAX_BLOCKS:
                        endpoint = False
                matched = self._detect(text, phrases, endpoint=endpoint)
                if matched and self._debounce > 0:
                    await asyncio.sleep(self._debounce)
                if self._phrase_snapshot()[0] != generation:
                    continue
                if monitor is not None:
                    monitor(_dbfs(samples), raw, matched, endpoint, missed)
                elif matched:
                    if log_text:
                        print(f"[sherpa] ✅ 감지: '{matched}' ← \"{text}\"")
                    if self._on_recognition:
                        self._on_recognition("detect", matched)
                    if self._phrase_snapshot()[0] != generation:
                        continue
                    return matched

                if endpoint or matched:
                    stream    = self._new_stream(phrases)
                    last_text = ""
                    recent = blocks = 0

    def close(self) -> None:
        pass

    # ── private ───────────────────────────────────────────────────────────────

    @staticmethod
    def _validate_phrases(phrases: tuple[str, ...]) -> tuple[str, ...]:
        if (not isinstance(phrases, tuple) or not 1 <= len(phrases) <= 64
                or any(not isinstance(value, str) or not value.strip() or len(value) > 81
                       for value in phrases)):
            raise ValueError("호출어 목록을 확인해 주세요.")
        return tuple(value.strip() for value in phrases)

    def _phrase_snapshot(self) -> tuple[int, tuple[str, ...]]:
        # Preserve lightweight legacy test/adaptor instances made via __new__.
        lock = getattr(self, "_phrase_lock", None)
        if lock is None:
            return 0, self._wake_phrases
        with lock:
            return self._phrase_generation, self._wake_phrases

    def _detect(self, text: str, phrases: tuple[str, ...] | None = None,
                *, endpoint: bool = False) -> str | None:
        """wake_phrases 중 텍스트에 포함된 키워드를 반환한다. 없으면 None."""
        current = phrases if phrases is not None else self._phrase_snapshot()[1]
        focused = getattr(self, "_prefer_name", False)
        for phrase in current:
            # A short name or an -이 liaison can be a fragment of normal speech.
            key = compact_phrase(phrase)
            if focused and (len(key) <= 2 or key.endswith(("이", "기"))):
                if not endpoint or compact_phrase(text).strip(".,!?~") != key:
                    continue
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
        def component(name: str) -> Path:
            if self._is_174m:
                return d / f"{name}-epoch-99-avg-1-chunk-16-left-128.int8.onnx"
            return _pick(d, f"{name}-epoch-99-avg-1.int8.onnx", f"{name}-epoch-99-avg-1.onnx")

        encoder, decoder, joiner = map(component, ("encoder", "decoder", "joiner"))
        tokens  = d / "tokens.txt"
        bpe     = d / "bpe.model"

        for p in (encoder, decoder, joiner, tokens):
            if not p.exists():
                raise RuntimeError(f"모델 파일 없음: {p}")

        bpe_vocab     = str(bpe) if bpe.exists() else ""
        modeling_unit = "bpe"    if bpe.exists() else "cjkchar"

        name_bias = self._prefer_name and (self._is_174m or bpe.exists())
        print(f"[sherpa] 모델 로딩: {d.name}  (tokenizer={'bpe' if name_bias else modeling_unit})")
        options = dict(
            tokens            = str(tokens),
            encoder           = str(encoder),
            decoder           = str(decoder),
            joiner            = str(joiner),
            # A single CPU thread avoids idle worker spin between laptop blocks.
            num_threads       = 1 if self._is_174m else 2,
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
        create = sherpa_onnx.OnlineRecognizer.from_transducer
        if name_bias:
            # Sherpa's hotword encoder expects a two-column text vocabulary,
            # not the binary SentencePiece model bundled with this recognizer.
            try:
                with tempfile.TemporaryDirectory(prefix="mindmate-wake-") as folder:
                    vocab = Path(folder) / "tokens.vocab"
                    _write_hint_vocab(tokens, vocab)
                    focused = dict(options, modeling_unit="bpe", bpe_vocab=str(vocab),
                                   decoding_method="modified_beam_search",
                                   max_active_paths=4, hotwords_score=2.0)
                    recognizer = create(**focused)
                self._can_bias = True
                return recognizer
            except (OSError, ValueError, RuntimeError, TypeError):
                if self._is_174m:
                    raise  # Allow the product to fall back to its previous model.
                print("[sherpa] 기본 호출어 인식기로 전환")
        return create(**options)


# ── 유틸 ──────────────────────────────────────────────────────────────────────

def _dbfs(samples: np.ndarray) -> int:
    power = float(np.mean(np.square(samples, dtype=np.float64))) if len(samples) else 0
    if power <= 0 or not math.isfinite(power):
        return -96
    return max(-96, min(0, round(10 * math.log10(power))))


def _write_hint_vocab(tokens: Path, destination: Path) -> None:
    """Approximate piece scores from frequency rank for encoding hints only."""
    entries = []
    for line in tokens.read_text(encoding="utf-8").splitlines():
        token, rank = line.split()
        index = int(rank)
        if index >= 3:
            entries.append(f"{token} {-math.log1p(index)-1.5}\n")
    if not entries:
        raise ValueError("Empty token list")
    destination.write_text("".join(entries), encoding="utf-8")

def _overlap_score(text: str, wakeword: str) -> float:
    """text 에 wakeword 가 포함되면 1.0, 아니면 LCS 비율."""
    text, wakeword = compact_phrase(text), compact_phrase(wakeword)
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
