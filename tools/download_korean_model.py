#!/usr/bin/env python3
"""한국어 sherpa-onnx 스트리밍 모델 자동 다운로드 스크립트.

실행:
  python tools/download_korean_model.py

다운로드 후 위치:
  models/sherpa-onnx-streaming-zipformer-korean-2024-06-16/
  --model 174m 사용 시 models/icefall-asr-ko-streaming-zipformer-174m/
"""

from __future__ import annotations

import argparse
import hashlib
import json
from urllib.parse import quote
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


ZIPFORMER_174M = "icefall-asr-ko-streaming-zipformer-174m"
REPO = "kangkyu/" + ZIPFORMER_174M
REVISION = "43f2ae25ceec9110d80b58d38419f02d618305b2"
WAKE_MODEL_FILES = {
    "decoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx":
        "f5dfa6c8609b29da86c739d4904889475c33b62e28e70c619952a0ee6c31416f",
    "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx":
        "e595e2e37f46078387868ffa656b775de787fa511cf851cf8e1892d7dbdabe54",
    "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx":
        "64efd9aeb71fb2278c713b3d5eb5ec45edf6b2ccd8716d3709044f17723c13fd",
    "tokens.txt":
        "435dfb9e0a2b6a79124f1a4d8f0f33a951b25384726e2e0d854f081533e6ec9d",
}

def verified_174m(directory: Path) -> bool:
    try:
        for name, expected in WAKE_MODEL_FILES.items():
            path = directory / name
            if path.is_symlink() or not path.is_file():
                return False
            with path.open("rb") as src:
                if hashlib.file_digest(src, "sha256").hexdigest() != expected:
                    return False
        return True
    except OSError:
        return False


def install_174m(destination: Path) -> None:
    """Download four pinned assets without overwriting an existing directory."""
    if destination.is_symlink():
        raise ValueError("Unexpected model directory symlink")
    if verified_174m(destination):
        return
    if destination.exists():
        raise ValueError("Modified or incomplete 174M folder. Back it up and move it before retrying.")
    with urllib.request.urlopen(
        f"https://huggingface.co/api/models/{REPO}/revision/{REVISION}", timeout=30
    ) as response:
        release = json.load(response)
    if release.get("sha") != REVISION:
        raise ValueError("Unexpected model revision")
    with tempfile.TemporaryDirectory(prefix=".wake-", dir=destination.parent) as tmp:
        staged = Path(tmp) / destination.name
        staged.mkdir()
        for name in WAKE_MODEL_FILES:
            paths = [item["rfilename"] for item in release["siblings"]
                     if item["rfilename"].rsplit("/", 1)[-1] == name]
            if len(paths) != 1 or ".." in paths[0].split("/"):
                raise ValueError(f"Cannot identify unique asset for {name}")
            url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{quote(paths[0])}"
            print(f"[174M] {name}")
            with urllib.request.urlopen(url, timeout=120) as src, (staged / name).open("xb") as dst:
                shutil.copyfileobj(src, dst)
        if not verified_174m(staged):
            raise ValueError("174M SHA-256 verification failed")
        staged.rename(destination)


def pi_model(root: Path) -> str:
    """Preserve existing model selections on update."""
    local = root / "settings" / "assistant_profile.pi.local.json"
    if not local.is_file():
        return "174m"
    profile = json.loads(local.read_text(encoding="utf-8"))
    if profile.get("wake_engine", "sherpa") != "sherpa":
        return "custom"
    path = profile.get("wake_model_path")
    if not path:
        return "2024"
    for name, directory in (("174m", ZIPFORMER_174M), ("2024", FINAL_DIR.name)):
        if (root / path).resolve() == (root / "models" / directory).resolve():
            return name
    return "custom"


def main() -> None:
    parser = argparse.ArgumentParser(description="Korean streaming wake model")
    parser.add_argument("--model", choices=["2024", "174m", "pi"], default="2024")
    parser.add_argument("--verify-only", action="store_true", help="Offline check of installed model")
    args = parser.parse_args()
    selected = pi_model(MODELS_DIR.parent) if args.model == "pi" else args.model
    if selected == "custom":
        if args.verify_only:
            sys.exit("Use raspberry_pi/check.sh for a custom model")
        print("[keep] Custom wake profile")
        return
    if selected == "174m":
        directory = MODELS_DIR / ZIPFORMER_174M
        if args.verify_only:
            if not verified_174m(directory):
                sys.exit("174M files missing or SHA-256 mismatch")
        else:
            MODELS_DIR.mkdir(parents=True, exist_ok=True)
            install_174m(directory)
        print("[ok] 174M INT8 chunk-16, 4 SHA-256 checks passed")
        return
    if args.verify_only:
        if not model_complete(FINAL_DIR):
            sys.exit("2024 files missing or empty")
        print("[ok] 2024 required files present")
        return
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
