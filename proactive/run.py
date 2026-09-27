"""이 파일을 실행하면 카메라·마이크 기반 proactive 관찰을 시작합니다."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def use_project_python() -> None:
    """준비된 .venv가 있으면 사용하고, 없으면 현재 Python으로 실행합니다."""
    executable = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if executable.exists() and Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
        raise SystemExit(subprocess.call([str(executable), str(Path(__file__).resolve()), *sys.argv[1:]]))


def configure_environment() -> None:
    """실행 위치와 모델 캐시를 이 파일이 있는 프로젝트 폴더로 고정합니다."""
    cache = ROOT / ".cache"
    temporary = ROOT / ".tmp"
    temporary.mkdir(exist_ok=True)
    for name, path in {
        "PIP_CACHE_DIR": cache / "pip",
        "TEMP": temporary,
        "TMP": temporary,
        "TORCH_HOME": cache / "torch",
        "HF_HOME": cache / "huggingface",
        "TFHUB_CACHE_DIR": cache / "tfhub",
        "YOLO_CONFIG_DIR": cache / "ultralytics",
    }.items():
        os.environ[name] = str(path)
    os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
    os.environ["GLOG_minloglevel"] = "2"
    os.chdir(ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(description="카메라·마이크로 proactive 관찰을 시작합니다.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--devices", action="store_true", help="사용 가능한 카메라·마이크 번호 확인")
    modes.add_argument("--avatar", action="store_true", help="3D 아바타와 사용자 주시 추정 실행")
    modes.add_argument("--prepare-models", action="store_true", help="공식 모델 3개 다운로드 및 SHA-256 검증 (센서 사용 안 함)")
    args = parser.parse_args()

    try:
        use_project_python()
        configure_environment()
        if args.prepare_models:
            from app.setup import prepare_models

            prepare_models(ROOT)
            return 0
        if args.avatar:
            from app.avatar.runtime import run_avatar

            return run_avatar(ROOT)
        if args.devices:
            import json
            from app.devices import list_devices

            print(json.dumps(list_devices(), ensure_ascii=False, indent=2))
            return 0

        from app.config import load_settings
        from app.live import run_live

        return run_live(load_settings(ROOT))
    except ModuleNotFoundError as error:
        print(f"[설치 필요] {error.name} 모듈이 없습니다.")
        print(f'"{sys.executable}" -m pip install -r "{ROOT / "requirements.txt"}"')
        return 2
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(f"[준비·설정 오류] {error}")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
