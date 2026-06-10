from __future__ import annotations

import sys
import importlib
from pathlib import Path

import sounddevice as sd


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
for path in (PROJECT_ROOT, SRC_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from src.config import load_config


def main() -> int:
    try:
        config = load_config()
    except Exception as exc:
        print(f"[config] fail: {exc}")
        return 1

    profile = config.profile
    print(f"[profile] {config.profile_name}")
    print(f"[engine] {profile.wake_engine}")

    ok = True

    if profile.wake_engine == "openwakeword":
        try:
            import openwakeword  # noqa: F401

            print("[dependency] ok: openwakeword")
        except Exception as exc:
            print(f"[dependency] missing: openwakeword ({exc})")
            ok = False

    if profile.wake_engine == "porcupine":
        try:
            import pvporcupine  # noqa: F401

            print("[dependency] ok: pvporcupine")
        except Exception as exc:
            print(f"[dependency] missing: pvporcupine ({exc})")
            ok = False

        for path in profile.wake_keyword_paths:
            exists = path.exists()
            print(f"[keyword] {'ok' if exists else 'missing'}: {path}")
            ok = ok and exists

        if profile.wake_model_path is not None:
            exists = profile.wake_model_path.exists()
            print(f"[model] {'ok' if exists else 'missing'}: {profile.wake_model_path}")
            ok = ok and exists

    if profile.wake_engine == "sherpa":
        for module_name, package_name in (
            ("numpy", "numpy"),
            ("sounddevice", "sounddevice"),
            ("sherpa_onnx", "sherpa-onnx"),
        ):
            try:
                importlib.import_module(module_name)
                print(f"[dependency] ok: {package_name}")
            except Exception as exc:
                print(f"[dependency] missing: {package_name} ({exc})")
                ok = False

        model_dir = profile.wake_model_path or (
            PROJECT_ROOT / "models" / "sherpa-onnx-streaming-zipformer-korean-2024-06-16"
        )
        required_files = (
            "encoder-epoch-99-avg-1.int8.onnx",
            "decoder-epoch-99-avg-1.int8.onnx",
            "joiner-epoch-99-avg-1.int8.onnx",
            "tokens.txt",
        )
        for filename in required_files:
            path = model_dir / filename
            exists = path.exists()
            print(f"[model] {'ok' if exists else 'missing'}: {path}")
            ok = ok and exists

    if profile.wake_engine == "openwakeword":
        for path in profile.wake_openwakeword_model_paths:
            exists = path.exists()
            print(f"[model] {'ok' if exists else 'missing'}: {path}")
            ok = ok and exists

        resource_dir = PROJECT_ROOT / "models" / "wakewords" / "openwakeword_resources"
        resource_paths = (
            resource_dir / "melspectrogram.onnx",
            resource_dir / "embedding_model.onnx",
        )
        for path in resource_paths:
            exists = path.exists()
            print(f"[resource] {'ok' if exists else 'missing'}: {path}")
            ok = ok and exists

    try:
        devices = sd.query_devices()
        default_input, default_output = sd.default.device
        print(f"[audio] devices={len(devices)} default_input={default_input} default_output={default_output}")
    except Exception as exc:
        print(f"[audio] fail: {exc}")
        ok = False

    print(f"[result] {'ready' if ok else 'not ready'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
