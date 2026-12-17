"""한국어 Zipformer 174M INT8 설치 및 네 파일의 SHA-256 검증."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

MODEL = "icefall-asr-ko-streaming-zipformer-174m"
REVISION = "43f2ae25ceec9110d80b58d38419f02d618305b2"
BASE = f"https://huggingface.co/kangkyu/{MODEL}/resolve/{REVISION}/"
FILES = {
    "decoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx": "f5dfa6c8609b29da86c739d4904889475c33b62e28e70c619952a0ee6c31416f",
    "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx": "e595e2e37f46078387868ffa656b775de787fa511cf851cf8e1892d7dbdabe54",
    "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx": "64efd9aeb71fb2278c713b3d5eb5ec45edf6b2ccd8716d3709044f17723c13fd",
    "tokens.txt": "435dfb9e0a2b6a79124f1a4d8f0f33a951b25384726e2e0d854f081533e6ec9d",
}


def verify(directory: Path) -> None:
    for name, expected in FILES.items():
        file = directory / name
        if not file.is_file() or file.is_symlink():
            raise ValueError(f"파일을 확인하세요. {name}")
        with file.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != expected:
                raise ValueError(f"SHA-256 불일치. {name}")


def install(root: Path, verify_only: bool) -> None:
    target = root / MODEL
    if verify_only or os.path.lexists(target):
        verify(target)
        return
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".zipformer-") as tmp:
        stage = Path(tmp) / MODEL
        stage.mkdir()
        for name in FILES:
            req = urllib.request.Request(BASE + name, headers={"User-Agent": "MindMateNotebook/1.0"})
            with urllib.request.urlopen(req, timeout=90) as response:
                with (stage / name).open("xb") as out:
                    shutil.copyfileobj(response, out, length=1024 * 1024)
        verify(stage)
        if os.path.lexists(target):
            raise FileExistsError("설치 경로가 이미 존재합니다.")
        stage.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true", help="다운로드 없이 설치된 파일 검사")
    args = parser.parse_args()
    try:
        install(Path(__file__).resolve().parents[1] / "models", args.verify_only)
    except (OSError, ValueError) as error:
        parser.exit(1, f"설치 확인 실패. {error}\n")
    print("Zipformer 174M INT8 파일 4개 검증 완료")
