#!/usr/bin/env python3
"""
한국어 웨이크워드 테스트 — sherpa-onnx 스트리밍 ASR

실시간으로 마이크 음성을 인식하고, 지정한 웨이크워드가 감지되면
알림을 출력합니다. 인식 중인 텍스트를 실시간으로 표시합니다.

━━━━━━━━━━ 사전 준비 ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. sherpa-onnx 설치 (프로젝트 venv 기준):
   .venv/Scripts/pip install "https://files.pythonhosted.org/packages/6a/6c/4f15592dde8c32f5f17f45067c5310afb55057b26b5ae95b1345eea38f55/sherpa_onnx-1.12.28-cp312-cp312-win_amd64.whl"

2. 한국어 스트리밍 모델 다운로드 (int8, 약 126 MB):
   https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-korean-2024-06-16.tar.bz2
   → 압축 해제 후 C:/path/to/mindmate/models/ 폴더에 저장
   → 결과 경로: C:/path/to/mindmate/models/sherpa-onnx-streaming-zipformer-korean-2024-06-16/

3. 실행:
   python tools/test_sherpa_wakeword.py
   python tools/test_sherpa_wakeword.py --wakeword 마인드메이트 --threshold 0.7
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

from __future__ import annotations

import argparse
import queue
import sys
import time
from pathlib import Path

# ── 경로 설정 ──────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR    = PROJECT_ROOT / "models" / "sherpa-onnx-streaming-zipformer-korean-2024-06-16"

ENCODER = MODEL_DIR / "encoder-epoch-99-avg-1.int8.onnx"
DECODER = MODEL_DIR / "decoder-epoch-99-avg-1.int8.onnx"
JOINER  = MODEL_DIR / "joiner-epoch-99-avg-1.int8.onnx"
TOKENS  = MODEL_DIR / "tokens.txt"
BPE     = MODEL_DIR / "bpe.model"

SAMPLE_RATE = 16_000   # Hz — 모델 요구사항
CHUNK_MS    = 200      # 한 번에 처리할 오디오 길이 (ms)
CHUNK_SIZE  = int(SAMPLE_RATE * CHUNK_MS / 1000)  # = 3200 samples


# ── 모델 존재 확인 ─────────────────────────────────────────────────────────────
def check_model() -> None:
    missing = []
    if not MODEL_DIR.exists():
        print(f"""
[오류] 모델 폴더가 없습니다.

  예상 경로: {MODEL_DIR}

  아래 URL에서 int8 모델을 다운로드하세요 (약 126 MB):
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-korean-2024-06-16.tar.bz2

  Windows PowerShell 다운로드 명령:
    cd C:\\path\\to\\mindmate\\models
    Invoke-WebRequest -Uri "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-korean-2024-06-16.tar.bz2" -OutFile model.tar.bz2
    tar -xf model.tar.bz2
""")
        sys.exit(1)

    for p in (ENCODER, DECODER, JOINER, TOKENS):
        if not p.exists():
            missing.append(str(p))

    if missing:
        print("[오류] 다음 파일이 없습니다:")
        for m in missing:
            print(f"  {m}")
        sys.exit(1)


# ── 인식기 빌드 ────────────────────────────────────────────────────────────────
def build_recognizer() -> "sherpa_onnx.OnlineRecognizer":
    try:
        import sherpa_onnx
    except ImportError:
        print("[오류] sherpa-onnx가 설치되지 않았습니다.")
        print("  .venv/Scripts/pip install sherpa-onnx 로 설치하세요.")
        sys.exit(1)

    bpe_vocab      = str(BPE) if BPE.exists() else ""
    modeling_unit  = "bpe"  if BPE.exists() else "cjkchar"

    print(f"[모델 로딩] {MODEL_DIR.name}")
    print(f"  tokenizer : {modeling_unit}  (bpe.model {'있음' if bpe_vocab else '없음'})")

    recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens            = str(TOKENS),
        encoder           = str(ENCODER),
        decoder           = str(DECODER),
        joiner            = str(JOINER),
        num_threads       = 2,
        sample_rate       = SAMPLE_RATE,
        enable_endpoint_detection = True,
        rule1_min_trailing_silence = 1.2,   # 1.2초 침묵 → 문장 종료
        rule2_min_trailing_silence = 0.8,
        rule3_min_utterance_length = 15.0,
        decoding_method   = "greedy_search",
        modeling_unit     = modeling_unit,
        bpe_vocab         = bpe_vocab,
        provider          = "cpu",
    )
    print("[모델 로딩] 완료\n")
    return recognizer


# ── 메인 테스트 루프 ───────────────────────────────────────────────────────────
def run_test(wakewords: list[str], threshold: float) -> None:
    try:
        import sounddevice as sd
        import numpy as np
    except ImportError as e:
        print(f"[오류] {e}")
        print("  pip install sounddevice numpy")
        sys.exit(1)

    recognizer = build_recognizer()
    stream     = recognizer.create_stream()
    audio_q: queue.Queue[np.ndarray] = queue.Queue()

    # 마이크 → 큐
    def _mic_callback(indata, frames, time_info, status):
        if status:
            print(f"\r[mic status] {status}", end="")
        audio_q.put(indata[:, 0].copy().astype(np.float32))

    kw_display = "  /  ".join(f"\033[1;33m{w}\033[0m" for w in wakewords)
    print("━" * 58)
    print("  sherpa-onnx 한국어 웨이크워드 테스트")
    print(f"  대상 키워드  : {kw_display}")
    print(f"  매칭 임계치  : {threshold:.2f}  (글자 비율 기준)")
    print("  종료         : Ctrl+C")
    print("━" * 58)
    print()

    detect_count = 0
    last_display = ""

    with sd.InputStream(
        samplerate = SAMPLE_RATE,
        channels   = 1,
        dtype      = "float32",
        blocksize  = CHUNK_SIZE,
        callback   = _mic_callback,
    ):
        print("[마이크 대기 중... 말씀해 주세요]\n")
        try:
            while True:
                # 오디오 청크 공급
                samples = audio_q.get()
                stream.accept_waveform(SAMPLE_RATE, samples)

                # 디코딩
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)

                text = recognizer.get_result(stream).strip()

                # ── 실시간 표시 ─────────────────────────────────────────────
                if text != last_display:
                    last_display = text
                    best_kw    = _best_match(text, wakewords)
                    bar        = _score_bar(text, best_kw)
                    score_val  = _overlap_score(text, best_kw)
                    print(
                        f"\r[인식] {text:<35}  "
                        f"유사도: {bar} {score_val:.2f}",
                        end="",
                        flush=True,
                    )

                # ── 웨이크워드 감지 ─────────────────────────────────────────
                matched_kw = _detect_any(text, wakewords, threshold)
                if matched_kw:
                    detect_count += 1
                    ts = time.strftime("%H:%M:%S")
                    print(f"\n")
                    print(f"  \033[1;32m✅ 웨이크워드 감지! [{detect_count}회] {ts}\033[0m")
                    print(f"     매칭 키워드  → \"{matched_kw}\"")
                    print(f"     인식 텍스트  → \"{text}\"")
                    print(f"  {'─' * 50}")
                    print()
                    # 스트림 리셋
                    stream = recognizer.create_stream()
                    last_display = ""

                # ── 엔드포인트 리셋 ─────────────────────────────────────────
                elif recognizer.is_endpoint(stream):
                    if text:
                        ts        = time.strftime("%H:%M:%S")
                        best_kw   = _best_match(text, wakewords)
                        score_val = _overlap_score(text, best_kw)
                        print(
                            f"\r[발화 종료 {ts}] \"{text}\"  "
                            f"유사도={score_val:.2f} (임계치={threshold:.2f})"
                            + " " * 5
                        )
                    stream = recognizer.create_stream()
                    last_display = ""

        except KeyboardInterrupt:
            print(f"\n\n[종료] 총 감지 횟수: {detect_count}회")


# ── 유사도 계산 ────────────────────────────────────────────────────────────────
def _overlap_score(text: str, wakeword: str) -> float:
    """텍스트가 wakeword와 얼마나 유사한지 0~1로 반환한다.

    - wakeword가 text에 포함되면 → 1.0
    - 아니면 LCS(최장 공통 연속 부분 문자열) 비율로 계산
    """
    if not text or not wakeword:
        return 0.0
    if wakeword in text:
        return 1.0

    best = 0
    wl = len(wakeword)
    for i in range(len(text)):
        for j in range(1, wl + 1):
            if text[i:i+j] == wakeword[:j]:
                best = max(best, j)

    return best / wl


def _best_match(text: str, wakewords: list[str]) -> str:
    """wakewords 중 text와 가장 유사도가 높은 키워드를 반환한다."""
    return max(wakewords, key=lambda w: _overlap_score(text, w))


def _detect_any(text: str, wakewords: list[str], threshold: float) -> str | None:
    """감지된 키워드를 반환한다. 없으면 None."""
    for w in wakewords:
        if _overlap_score(text, w) >= threshold:
            return w
    return None


def _score_bar(text: str, wakeword: str, width: int = 10) -> str:
    """유사도를 시각적 바로 표시한다."""
    score = _overlap_score(text, wakeword)
    filled = int(score * width)
    color = "\033[32m" if score >= 1.0 else ("\033[33m" if score > 0.5 else "\033[37m")
    return f"{color}[{'█' * filled}{'░' * (width - filled)}]\033[0m"


# ── 진입점 ─────────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(
        description="sherpa-onnx 한국어 웨이크워드 실시간 테스트",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--wakeword", "-w",
        default="마인드메이트야,마인드메이트",
        help="감지할 웨이크워드. 쉼표로 여러 개 지정 가능 (기본값 마인드메이트야, 마인드메이트)",
    )
    parser.add_argument(
        "--threshold", "-t",
        type=float,
        default=1.0,
        help="감지 임계치 0~1 (기본: 1.0 = 완전 일치, 0.7 = 70%% 이상 유사)",
    )
    args = parser.parse_args()
    args.wakewords = [w.strip() for w in args.wakeword.split(",") if w.strip()]

    check_model()
    run_test(args.wakewords, args.threshold)


if __name__ == "__main__":
    main()
