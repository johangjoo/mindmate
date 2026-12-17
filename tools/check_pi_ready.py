from __future__ import annotations

import sys
import importlib
import importlib.util
import argparse
import json
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import quote

import sounddevice as sd


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"
for path in (PROJECT_ROOT, SRC_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from src.config import load_config
from raspberry_pi.configure import valid_remote_url
# src/tools.py is also importable as "tools". Load this sibling unambiguously.
_spec = importlib.util.spec_from_file_location("pi_model_download", Path(__file__).with_name("download_korean_model.py"))
if _spec is None or _spec.loader is None:
    raise ImportError("Missing Pi model installer")
_download = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_download)
ZIPFORMER_174M = _download.ZIPFORMER_174M
verified_174m = _download.verified_174m
model_complete = _download.model_complete


def check_network(config) -> bool:
    """GET-only verification. Never build memory packs or extract sessions."""
    if not (valid_remote_url(config.memory_server_url) and config.memory_user_id and config.memory_api_key):
        print("[memory] Set a remote server URL, registered user ID and API key in .env")
        return False
    targets = [(
        "memory", config.memory_server_url + "/users/" + quote(config.memory_user_id, safe=""),
        {"X-API-Key": config.memory_api_key},
    )]
    if config.output_mode == "cosyvoice_tts":
        if not valid_remote_url(config.tts_server_url, allow_loopback=True):
            print("[tts] Set the remote GPU server URL in .env")
            return False
        public = config.memory_server_url.rstrip('/')+'/users/'+quote(config.memory_user_id,safe='')+'/inference/tts'
        headers = {"X-API-Key":config.memory_api_key} if config.tts_server_url == public else {}
        targets.append(("tts", config.tts_server_url + "/health", headers))
    ok = True
    for name, url, headers in targets:
        try:
            request = Request(url, headers={"Accept": "application/json", "User-Agent": "MindmateRaspberryPi/1.0", **headers})
            with urlopen(request, timeout=10) as response:
                body = json.load(response)
            if not isinstance(body, dict) or (name == "tts" and body.get("status") != "ready"):
                raise ValueError("Service not ready")
            print(f"[{name}] authenticated user OK" if name == "memory" else "[tts] ready")
        except (OSError, ValueError) as exc:
            # Never print response bodies, URLs containing credentials, or keys.
            detail = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            print(f"[{name}] failed ({detail}); check .env and server availability")
            ok = False
    return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--network", action="store_true", help="Verify remote user auth and optional TTS via GET only")
    args = parser.parse_args()
    try:
        config = load_config()
    except Exception as exc:
        print(f"[config] fail: {exc}")
        return 1

    profile = config.profile
    print(f"[profile] {config.profile_name}")
    print(f"[engine] {profile.wake_engine}")

    ok = True
    if profile.wake_engine not in {"sherpa", "porcupine"}:
        print(f"[engine] unsupported: {profile.wake_engine}")
        return 1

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
        if model_dir.name == ZIPFORMER_174M:
            valid = verified_174m(model_dir)
            print("[model] 174M INT8 SHA-256", "ok" if valid else "missing or invalid")
        else:
            valid = model_complete(model_dir)
            print("[model] 2024 required files", "ok" if valid else "missing or empty")
        ok = ok and valid

    try:
        from src.audio.sounddevice_io import choose_stream_settings
        devices = sd.query_devices()
        default_input, default_output = sd.default.device
        print(f"[audio] devices={len(devices)} default_input={default_input} default_output={default_output}")
        for kind, selected in (("input", profile.input_device), ("output", profile.output_device)):
            rate, device = choose_stream_settings(kind, selected, profile.sample_rate, 1)
            checker = sd.check_input_settings if kind == "input" else sd.check_output_settings
            checker(device=device, samplerate=rate, channels=1, dtype="int16")
            print(f"[audio] {kind}: {sd.query_devices(device, kind)['name']} ({rate} Hz)")
        if profile.wake_engine == "sherpa":
            # Wakeword uses 16 kHz directly, unlike the resampling voice stream.
            sd.check_input_settings(device=None if profile.input_device == "default" else profile.input_device,
                                    samplerate=16000, channels=1, dtype="float32")
    except Exception as exc:
        print(f"[audio] fail: {exc}")
        ok = False

    if args.network:
        ok = check_network(config) and ok

    print(f"[result] {'ready' if ok else 'not ready'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
