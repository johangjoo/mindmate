from __future__ import annotations

import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path


MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-ko-0.22.zip"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "models"
TARGET_DIR = MODELS_DIR / "vosk-model-small-ko-0.22"


def main() -> None:
    if TARGET_DIR.exists():
        print(f"모델이 이미 존재합니다: {TARGET_DIR}")
        return

    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as temp_dir:
        zip_path = Path(temp_dir) / "vosk-model-small-ko-0.22.zip"
        print(f"모델 다운로드 중: {MODEL_URL}")
        urllib.request.urlretrieve(MODEL_URL, zip_path)

        extract_dir = Path(temp_dir) / "extract"
        extract_dir.mkdir(parents=True, exist_ok=True)

        print("압축 해제 중...")
        with zipfile.ZipFile(zip_path, "r") as archive:
            archive.extractall(extract_dir)

        extracted_model_dir = extract_dir / "vosk-model-small-ko-0.22"
        if not extracted_model_dir.exists():
            raise RuntimeError("압축 해제 후 모델 디렉터리를 찾지 못했습니다.")

        print(f"모델 복사 중: {TARGET_DIR}")
        shutil.copytree(extracted_model_dir, TARGET_DIR)

    print("완료되었습니다.")


if __name__ == "__main__":
    main()
