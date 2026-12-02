"""Interactive PC comparison; preserve the existing memory server and identity."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv
from config import load_config

MODES = {"1": "realtime_audio", "2": "cosyvoice_tts"}
TTS_LOG = ROOT / "logs/voice_compare/cosyvoice-server.log"


def comparison_environment(mode: str) -> dict[str, str]:
    if mode not in MODES.values():
        raise ValueError("Unknown voice output mode")
    env = os.environ.copy()
    env.update({
        "MINDMATE_PROFILE": "pc", "MINDMATE_OUTPUT_MODE": mode,
        "MINDMATE_UI_ENABLED": "true", "PYTHONUNBUFFERED": "1",
        "PYTHONUTF8": "1",
    })
    return env


def get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 5) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "MindmateRaspberryPi/1.0", **(headers or {})})
    with urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def check_memory(config) -> bool:
    print(f"[DB] 기존 기억 서버: {config.memory_server_url}", flush=True)
    if not (config.memory_server_url and config.memory_user_id and config.memory_api_key):
        print("[DB] .env의 기억 서버 주소·사용자·키 설정이 필요합니다.")
        return False
    try:
        # Read-only user verification; don't build a memory-pack or apply schema.
        get_json(
            f"{config.memory_server_url}/users/{config.memory_user_id}",
            {"X-API-Key": config.memory_api_key}, timeout=10,
        )
    except HTTPError as exc:
        print(f"[DB] HTTP {exc.code}: 기존 서버 연결/인증을 확인해 주세요. 주소와 키는 변경하지 않았습니다.")
        return False
    except (URLError, TimeoutError, OSError, ValueError):
        print("[DB] 기존 서버에 연결하지 못했습니다. 서버와 네트워크를 확인해 주세요.")
        return False
    print("[DB] 기존 사용자 인증 확인 완료. 대화의 기억 조회·저장·추출을 그대로 사용합니다.")
    return True


def check_devices(config) -> bool:
    import sounddevice as sd
    from audio.sounddevice_io import choose_stream_settings
    try:
        for kind, selected in (("input", config.profile.input_device), ("output", config.profile.output_device)):
            rate, device = choose_stream_settings(kind, selected, config.profile.sample_rate, 1)
            checker = sd.check_input_settings if kind == "input" else sd.check_output_settings
            checker(device=device, samplerate=rate, channels=1, dtype="int16")
            name = sd.query_devices(device, kind)["name"]
            print(f"[오디오] {kind}: {name} ({rate} Hz)")
        if config.profile.wake_engine == "sherpa":
            import sherpa_onnx  # noqa: F401
            model = config.profile.wake_model_path
            required = ("encoder-epoch-99-avg-1", "decoder-epoch-99-avg-1", "joiner-epoch-99-avg-1")
            if model is None or not (model / "tokens.txt").is_file():
                raise FileNotFoundError("Wakeword model")
            for stem in required:
                if not any((model / (stem + ending)).is_file() for ending in (".int8.onnx", ".onnx")):
                    raise FileNotFoundError("Wakeword model")
    except Exception as exc:
        print(f"[준비] 오디오 또는 호출어 모델 점검 실패: {type(exc).__name__}")
        print("       tools/list_audio_devices.py와 PC 프로필을 확인해 주세요.")
        return False
    print("[준비] 오디오 설정과 호출어 모델 확인 완료")
    return True


def tts_ready(url: str) -> bool:
    try:
        from tts_client import CosyVoiceTTSClient
        client = CosyVoiceTTSClient.from_config(load_config())
        headers = client.auth_headers() if url == client.base_url else {}
        return get_json(url + "/health", headers=headers, timeout=5).get("status") == "ready"
    except (OSError, ValueError):
        return False


def port_is_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def ensure_tts(config, start: bool) -> bool:
    url = config.tts_server_url
    if tts_ready(url):
        print(f"[CosyVoice] 준비됨: {url}")
        return True
    if not start:
        print(f"[CosyVoice] 아직 준비되지 않음: {url}")
        return False
    target = urlsplit(url)
    if os.name != "nt" or target.scheme != "http" or target.hostname not in {"localhost", "127.0.0.1"} or target.path not in {"", "/"}:
        print("[CosyVoice] 설정된 서버를 먼저 실행해 주세요. 자동 시작은 Windows PC의 로컬 서버만 지원합니다.")
        return False
    port = target.port or 80
    # Don't start a duplicate if another program or a starting server owns the port.
    occupied = port_is_open(target.hostname, port)
    process = None
    if not occupied:
        TTS_LOG.parent.mkdir(parents=True, exist_ok=True)
        script = ROOT / "tts_experiments/cosyvoice3/scripts/server.ps1"
        with TTS_LOG.open("ab") as log:
            process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Port", str(port)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        print("[CosyVoice] WSL의 모델을 불러오는 중입니다. 준비되면 두 모드를 번갈아 사용할 수 있습니다.", flush=True)
    else:
        print("[CosyVoice] 해당 포트의 서버가 준비되는지 확인합니다.", flush=True)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if tts_ready(url):
            print(f"[CosyVoice] 준비 완료: {url}", flush=True)
            print("[CosyVoice] 비교 프로그램을 닫아도 합성 서버는 계속 실행됩니다.")
            return True
        if process is not None and process.poll() is not None:
            break
        time.sleep(1)
    print(f"[CosyVoice] 준비 실패. 로그: {TTS_LOG}")
    return False


def run_mode(mode: str, config) -> bool:
    print(f"\n=== {'1. Realtime 음성' if mode == 'realtime_audio' else '2. Realtime + CosyVoice'} ===", flush=True)
    if not check_devices(config) or not check_memory(config):
        print("기존 DB를 사용하는 비교를 위해 준비가 완료된 뒤 다시 선택해 주세요.")
        return False
    if mode == "cosyvoice_tts" and not ensure_tts(config, start=True):
        return False
    if port_is_open("127.0.0.1", 8766):
        print("[화면] 기존 음성 프로그램 또는 화면 미리보기가 실행 중입니다. 종료한 뒤 다시 선택해 주세요.")
        return False
    print("\n'진석아'로 시작한 뒤 같은 질문을 해보세요.")
    print("대화 중 /exit 입력: 대화 저장 후 비교 메뉴로 돌아갑니다.")
    print("또는 '대화 종료'라고 말하고 저장을 기다린 뒤 Ctrl+C를 누르세요.")
    print("화면: http://127.0.0.1:8766/\n", flush=True)
    child = subprocess.Popen([sys.executable, str(ROOT / "src/main.py")], cwd=ROOT, env=comparison_environment(mode))
    try:
        child.wait()
    except KeyboardInterrupt:
        # Windows console delivers Ctrl+C to the child as well.
        print("\n음성 프로그램 종료를 기다립니다…", flush=True)
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.terminate()
            child.wait()
    return child.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PC voice comparison with the existing memory DB")
    parser.add_argument("--mode", choices=tuple(MODES.values()))
    parser.add_argument("--check", action="store_true", help="Read-only checks; no voice session")
    parser.add_argument("--prepare-tts", action="store_true", help="Start the configured local CosyVoice server if needed")
    args = parser.parse_args()
    os.chdir(ROOT)
    load_dotenv(ROOT / ".env")
    # Only the launcher process selects the PC profile. Existing .env stays intact.
    os.environ["MINDMATE_PROFILE"] = "pc"
    try:
        config = load_config()
    except RuntimeError as exc:
        print(f"설정을 확인해 주세요: {exc}")
        return 1
    if args.check:
        audio_ok = check_devices(config)
        memory_ok = check_memory(config)
        tts_ok = ensure_tts(config, start=args.prepare_tts)
        return 0 if audio_ok and memory_ok and tts_ok else 1
    if args.prepare_tts and not ensure_tts(config, start=True):
        return 1
    if args.mode:
        return 0 if run_mode(args.mode, config) else 1
    while True:
        print("\nMindMate 음성 비교 — 기존 DB 연결 유지")
        print("1. Realtime 음성으로 대답")
        print("2. Realtime 텍스트 → CosyVoice 음성으로 대답")
        print("0. 비교 프로그램 종료")
        try:
            choice = input("선택: ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if choice == "0":
            return 0
        if choice in MODES:
            run_mode(MODES[choice], config)


if __name__ == "__main__":
    raise SystemExit(main())
