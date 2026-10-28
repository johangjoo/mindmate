#!/usr/bin/env python3
"""한국어 sherpa-onnx 스트리밍 모델 자동 다운로드 스크립트.

실행:
  python tools/download_korean_model.py

다운로드 후 위치:
  C:/Mindmate/models/sherpa-onnx-streaming-zipformer-korean-2024-06-16/
"""

from __future__ import annotations

import os
import sys
import tarfile
import shutil
import tempfile
import urllib.request
from pathlib import Path

MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "asr-models/sherpa-onnx-streaming-zipformer-korean-2024-06-16.tar.bz2"
)
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
TAR_FILE   = MODELS_DIR / "korean_model.tar.bz2"
FINAL_DIR  = MODELS_DIR / "sherpa-onnx-streaming-zipformer-korean-2024-06-16"
REQUIRED_FILES = tuple(f"{part}-epoch-99-avg-1.int8.onnx" for part in ("encoder", "decoder", "joiner")) + ("tokens.txt",)


def model_complete(directory: Path) -> bool:
    return all((directory / name).is_file() and (directory / name).stat().st_size > 0 for name in REQUIRED_FILES)


def unpack_model(archive: Path, destination: Path) -> None:
    # Stage/validate first: an interrupted extraction must not look installed.
    with tempfile.TemporaryDirectory(prefix=".sherpa-", dir=destination.parent) as temporary:
        stage = Path(temporary)
        with tarfile.open(archive, "r:bz2") as tar:
            members = tar.getmembers()
            for member in members:
                target = (stage / member.name).resolve()
                if not target.is_relative_to(stage.resolve()) or not (member.isfile() or member.isdir()):
                    raise ValueError("Unsafe model archive entry")
            tar.extractall(stage, members=members, filter="data")
        extracted = stage / destination.name
        if not model_complete(extracted):
            raise ValueError("Model archive is missing required files")
        shutil.copytree(extracted, destination, dirs_exist_ok=True)


def _progress_hook(block_num: int, block_size: int, total_size: int) -> None:
    downloaded = block_num * block_size
    if total_size > 0:
        pct = min(100, downloaded * 100 / total_size)
        mb  = downloaded / 1_048_576
        tot = total_size / 1_048_576
        bar = "#" * int(pct / 5) + "." * (20 - int(pct / 5))
        print(f"\r  [{bar}] {pct:5.1f}%  {mb:.1f}/{tot:.1f} MB", end="", flush=True)


def main() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    if model_complete(FINAL_DIR):
        print(f"[OK] 모델이 이미 있습니다: {FINAL_DIR}")
        return

    print("한국어 스트리밍 ASR 모델을 다운로드합니다 (int8 포함, 약 560 MB).")
    print(f"  URL : {MODEL_URL}")
    print(f"  저장 : {TAR_FILE}")
    print()

    try:
        urllib.request.urlretrieve(MODEL_URL, TAR_FILE, reporthook=_progress_hook)
    except Exception as exc:
        print(f"\n[오류] 다운로드 실패: {exc}")
        if TAR_FILE.exists():
            TAR_FILE.unlink()
        sys.exit(1)

    print(f"\n\n[압축 해제 중] {TAR_FILE.name} → {MODELS_DIR}")
    unpack_model(TAR_FILE, FINAL_DIR)

    TAR_FILE.unlink()
    print(f"[완료] 모델 경로: {FINAL_DIR}")

    # int8 파일 확인
    int8_files = list(FINAL_DIR.glob("*.int8.onnx"))
    print(f"\nint8 모델 파일 ({len(int8_files)}개):")
    for f in sorted(int8_files):
        size_mb = f.stat().st_size / 1_048_576
        print(f"  {f.name:<55} {size_mb:>7.1f} MB")


if __name__ == "__main__":
    main()
