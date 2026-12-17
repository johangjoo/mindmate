#!/usr/bin/env python3
"""Pi 현장 진단. 음성/영상은 메모리에서 측정 후 폐기하며 저장·전송하지 않는다.

프로젝트 루트에서 .venv-pi/bin/python raspberry_pi/robot_check.py --help
장치 설정/믹서/서비스/GPIO 모드는 변경하지 않는다. 각 검사는 제한시간이 있는
별도 프로세스에서 실행된다. 스피커 검사는 낮은 디지털 진폭의 확인음을 낸다.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath


CHECKS = ("mic", "speaker", "camera", "pir")
LABELS = {"mic": "마이크", "speaker": "스피커", "camera": "카메라", "pir": "인체감지센서"}
DEFAULT_PROFILE = Path(__file__).resolve().parents[1] / "settings/assistant_profile.pi.local.json"
CAMERA_PYTHON_KEY = "MINDMATE_GESTURE_CAMERA_PYTHON"


def bounded_number(low, high):
    def parse(value):
        number = float(value)
        if not math.isfinite(number) or not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{low}~{high} 범위로 입력하세요.")
        return number
    return parse


def device_value(value):
    return int(value) if value is not None and str(value).isdigit() else value


def parser():
    p = argparse.ArgumentParser(description="Pi 장치 진단: 녹음·영상 저장/전송 및 설정 변경 없음")
    p.add_argument("check", nargs="?", choices=(*CHECKS, "all"), default="all",
                   help="mic 마이크 / speaker 확인음 / camera 영상 통계 / pir 감지 전환 / all 전체")
    p.add_argument("--seconds", type=bounded_number(.5, 30), default=4., help="마이크·카메라 관측 초 (기본 4, 최대 30)")
    p.add_argument("--pir-seconds", type=bounded_number(1, 120), default=15., help="PIR 관측 초 (기본 15, 최대 120)")
    p.add_argument("--profile", type=Path, default=DEFAULT_PROFILE, help="기존 Pi 오디오 프로필 경로 (읽기만)")
    p.add_argument("--input-device", type=device_value, help="이번 마이크 검사 장치 번호 또는 이름")
    p.add_argument("--output-device", type=device_value, help="이번 확인음 출력 장치 번호 또는 이름")
    p.add_argument("--sample-rate", type=int, choices=(16000, 24000, 44100, 48000), help="이번 오디오 검사 샘플레이트")
    p.add_argument("--camera-index", type=int, default=0,
                   help="Picamera2 번호 (기본 0). Linux 카메라는 MINDMATE_GESTURE_CAMERA_PYTHON 또는 /usr/bin/python3 사용")
    p.add_argument("--json", action="store_true", help="표준출력에 JSON 1개, 진행 안내는 표준오류")
    p.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    return p


def result(check, status, message, **measurements):
    return {"check": check, "status": status, "message": message, "measurements": measurements}


def audio_options(args):
    profile = {}
    if args.profile.exists():
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            raise ValueError("오디오 프로필이 JSON 객체가 아닙니다.")
    rate = args.sample_rate or profile.get("sample_rate", 24000)
    if type(rate) is not int or not 8000 <= rate <= 96000:
        raise ValueError("프로필의 sample_rate를 확인하세요.")
    return (rate,
            args.input_device if args.input_device is not None else profile.get("input_device"),
            args.output_device if args.output_device is not None else profile.get("output_device"))


def inspect_default_audio_source():
    """Optional, read-only route hint; never switch the PipeWire default."""
    try:
        completed = subprocess.run(["wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"],
                                   capture_output=True, text=True, check=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return {"status": "unverified", "note": "PipeWire 기본 소스를 조회하지 못했습니다. 기존 입력으로 측정합니다."}
    allowed = {"node.name", "node.description", "node.nick", "api.alsa.card.name",
               "api.alsa.card.longname", "alsa.card_name", "device.description"}
    properties = {}
    for line in completed.stdout.splitlines():
        match = re.fullmatch(r'\s*\*?\s*([\w.]+)\s*=\s*"(.*)"\s*', line)
        if match and match.group(1) in allowed:
            properties[match.group(1)] = match.group(2)[:256]
    named = any(word in value.lower() for value in properties.values() for word in ("respeaker", "seeed"))
    return {"status": "observed" if properties else "unverified", "properties": properties,
            "respeaker_named": named,
            "note": "PipeWire 기본 소스 표시입니다. PortAudio default의 실제 연결 경로를 이것만으로 확정하지는 않습니다."}


def check_mic(args):
    import numpy as np
    import sounddevice as sd
    rate, selected, _ = audio_options(args)
    info = sd.query_devices(selected, "input")
    name = str(info["name"])
    direct_respeaker = any(word in name.lower() for word in ("respeaker", "seeed"))
    generic_default = name.strip().lower() in ("default", "pipewire", "pulse", "pulseaudio", "sysdefault")
    if not direct_respeaker and not generic_default:
        return result("mic", "error", "선택된 입력이 ReSpeaker로 식별되지 않습니다. 장치 목록을 확인하고 --input-device로 지정하세요.", device=name)
    route = inspect_default_audio_source() if generic_default else None
    sd.check_input_settings(device=selected, samplerate=rate, channels=1, dtype="float32")
    count, squares, peak, clipped, overflows = 0, 0., 0., 0, 0
    blocks = []
    target = int(rate * args.seconds)
    with sd.InputStream(device=selected, samplerate=rate, channels=1, dtype="float32") as stream:
        while count < target:
            data, overflow = stream.read(min(1024, target - count))
            if not np.isfinite(data).all():
                raise ValueError("마이크에서 유효하지 않은 샘플을 받았습니다.")
            values = data.astype(np.float64)
            power = float(np.sum(values * values))
            n = values.size
            if not n:
                raise ValueError("마이크 입력 샘플이 없습니다.")
            count += n
            squares += power
            peak = max(peak, float(np.max(np.abs(values))))
            clipped += int(np.count_nonzero(np.abs(values) >= .999))
            overflows += int(overflow)
            blocks.append(math.sqrt(power / n))
    rms = math.sqrt(squares / count)
    status = "observed" if rms > 0 and not clipped and not overflows else "review"
    message = "입력 측정 완료. 말할 때 RMS 변화와 실제 음성 인식은 별도 확인하세요."
    if generic_default:
        message = "기존 기본 입력을 측정했습니다. " + (
            "PipeWire 기본 소스에 ReSpeaker 이름이 표시됩니다. " if route.get("respeaker_named") else
            "ReSpeaker 연결 경로는 이름만으로 확인하지 못했습니다. ") + "말할 때 RMS 변화와 실제 음성 인식은 별도 확인하세요."
    return result("mic", status, message,
                  device=name, sample_rate=rate, samples=count, seconds=count / rate,
                  device_is_respeaker=direct_respeaker, pipewire_default_source=route,
                  rms=rms, rms_dbfs=20 * math.log10(rms) if rms else None,
                  block_rms_min=min(blocks), block_rms_max=max(blocks), peak=peak,
                  clipped_samples=clipped, overflow_blocks=overflows)


def check_speaker(args):
    import numpy as np
    import sounddevice as sd
    rate, _, selected = audio_options(args)
    info = sd.query_devices(selected, "output")
    channels = min(2, int(info["max_output_channels"]))
    if channels < 1:
        raise ValueError("출력 채널이 없습니다.")
    sd.check_output_settings(device=selected, samplerate=rate, channels=channels, dtype="float32")
    t = np.arange(int(rate * .25)) / rate
    envelope = np.clip(np.minimum(t / .02, (.25 - t) / .02), 0, 1)
    tones = [(.02 * np.sin(2 * np.pi * frequency * t) * envelope).astype("float32")
             for frequency in (700, 1100)]
    mono = np.concatenate((tones[0], np.zeros(int(rate * .2), dtype="float32"), tones[1]))
    audio = np.repeat(mono[:, None], channels, axis=1)
    with sd.OutputStream(device=selected, samplerate=rate, channels=channels, dtype="float32") as stream:
        underflow = stream.write(audio)
    return result("speaker", "review", "짧은 확인음 2개를 전송했습니다. 실제로 들렸는지는 사용자가 확인해야 합니다. 시스템 음량은 변경하지 않았습니다.",
                  device=str(info["name"]), sample_rate=rate, seconds=len(mono) / rate,
                  digital_peak=.02, underflow=bool(underflow), heard=None)


def check_camera(args):
    import numpy as np
    from picamera2 import Picamera2
    cameras = Picamera2.global_camera_info()
    if not 0 <= args.camera_index < len(cameras):
        raise ValueError("선택한 카메라가 없습니다. 연결 상태와 --camera-index를 확인하세요.")
    model = str(cameras[args.camera_index].get("Model", "unknown"))
    if "imx219" not in model.lower():
        return result("camera", "error", "선택한 카메라가 IMX219가 아닙니다. 다른 장치로 자동 전환하지 않았습니다.", model=model)
    cam = Picamera2(args.camera_index)
    means, deviations, times = [], [], []
    try:
        cam.configure(cam.create_video_configuration(main={"size": (640, 480), "format": "RGB888"},
                                                     buffer_count=2, controls={"FrameRate": 10}))
        cam.start()
        deadline = time.monotonic() + args.seconds
        while time.monotonic() < deadline:
            frame = cam.capture_array()
            if frame.size == 0:
                raise ValueError("빈 카메라 프레임입니다.")
            times.append(time.monotonic())
            means.append(float(np.mean(frame)))
            deviations.append(float(np.std(frame)))
            shape = list(frame.shape)
    finally:
        cam.close()
    if not times:
        raise ValueError("관측 시간 동안 프레임이 없었습니다.")
    fps = (len(times) - 1) / (times[-1] - times[0]) if len(times) > 1 and times[-1] > times[0] else None
    return result("camera", "observed", "영상 프레임을 받았습니다. 밝기 통계만 측정했으며 선명도·장면 내용은 확인하지 않았습니다.",
                  model=model, frames=len(times), shape=shape, fps=fps,
                  mean_brightness_0_255=sum(means) / len(means), mean_pixel_std=sum(deviations) / len(deviations))


def read_pir():
    completed = subprocess.run(["pinctrl", "get", "27"], capture_output=True, text=True, check=True, timeout=1)
    match = re.fullmatch(r"\s*27:\s+ip\b[^|]*\|\s*(hi|lo)\b[^\n]*\s*", completed.stdout)
    if match is None:
        raise ValueError("BCM27이 읽을 수 있는 입력(ip)이 아닙니다. 핀 모드는 자동 변경하지 않았습니다.")
    return int(match.group(1) == "hi")


def summarize_levels(levels):
    return {"samples": len(levels), "low_samples": levels.count(0), "high_samples": levels.count(1),
            "rising_edges": sum(a == 0 and b == 1 for a, b in zip(levels, levels[1:])),
            "falling_edges": sum(a == 1 and b == 0 for a, b in zip(levels, levels[1:])),
            "initial": levels[0] if levels else None, "final": levels[-1] if levels else None}


def check_pir(args):
    deadline = time.monotonic() + args.pir_seconds
    levels = []
    while time.monotonic() < deadline:
        levels.append(read_pir())
        time.sleep(.1)
    stats = summarize_levels(levels)
    changed = stats["rising_edges"] + stats["falling_edges"]
    return result("pir", "observed" if changed else "review",
                  "입력 전환을 관측했습니다. 움직임과 대응하는지 확인하세요." if changed else
                  "입력 전환을 관측하지 못했습니다. 센서 예열·유지시간·움직임·배선을 확인하세요. 이것만으로 고장은 확정할 수 없습니다.",
                  bcm_pin=27, physical_pin=13, observation_seconds=args.pir_seconds, poll_seconds=.1, **stats)


def worker(args):
    start = time.monotonic()
    try:
        # Third-party Python notices must not contaminate the JSON protocol.
        with contextlib.redirect_stdout(sys.stderr):
            data = {"mic": check_mic, "speaker": check_speaker, "camera": check_camera, "pir": check_pir}[args.check](args)
    except Exception as exc:
        data = result(args.check, "error", "장치 확인 실패. 연결·권한·의존성과 다른 프로그램의 사용 여부를 확인하세요. 서비스나 설정은 변경하지 않았습니다.",
                      error_type=type(exc).__name__, error=str(exc)[:600])
    data["elapsed_seconds"] = round(time.monotonic() - start, 3)
    print(json.dumps(data, ensure_ascii=False, allow_nan=False), flush=True)
    return 1 if data["status"] == "error" else 0


def camera_python_from_file():
    """Read only one literal .env key; no shell, expansion or environment writes."""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if not env_file.is_file():
        return None
    selected = None
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?" + CAMERA_PYTHON_KEY + r"\s*=\s*(.*?)\s*", line)
        if not match:
            continue
        value = match.group(1)
        if value.startswith(("'", '"')):
            quoted = re.fullmatch(r"(['\"])(.*?)\1\s*(?:#.*)?", value)
            if quoted is None:
                raise ValueError("카메라 Python 경로의 따옴표 형식을 확인하세요.")
            value = quoted.group(2)
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        selected = value
    return selected


def worker_python(check):
    if check != "camera" or not sys.platform.startswith("linux"):
        return sys.executable
    configured = os.environ.get(CAMERA_PYTHON_KEY)
    if configured is None:
        configured = camera_python_from_file()
    selected = configured.strip() if configured else "/usr/bin/python3"
    path = PurePosixPath(selected)
    if (not path.is_absolute() or not re.fullmatch(r"python(?:3(?:\.\d+)?)?", path.name)
            or any(char in selected for char in ("\x00", "\n", "\r"))):
        raise ValueError("카메라 Python은 절대 경로의 python/python3 실행 파일만 지정하세요. 명령이나 추가 인수는 허용하지 않습니다.")
    if not Path(selected).is_file() or not os.access(selected, os.X_OK):
        raise ValueError("지정된 카메라 Python 실행 파일을 사용할 수 없습니다. 경로와 실행 권한을 확인하세요.")
    return selected


def run_isolated(check, args):
    try:
        executable = worker_python(check)
    except (ValueError, OSError) as exc:
        return result(check, "error", "카메라 Python 설정을 확인하세요. 다른 명령은 실행하지 않았습니다.", error=str(exc)[:600])
    command = [executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), check, "--_worker",
               "--seconds", str(args.seconds), "--pir-seconds", str(args.pir_seconds),
               "--profile", str(args.profile), "--camera-index", str(args.camera_index)]
    for option, value in (("--input-device", args.input_device), ("--output-device", args.output_device), ("--sample-rate", args.sample_rate)):
        if value is not None:
            command.extend((option, str(value)))
    timeout = (args.pir_seconds if check == "pir" else args.seconds if check in ("mic", "camera") else 1) + 15
    try:
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return result(check, "error", "제한시간을 넘겨 이 검사 프로세스를 종료했습니다. 다른 서비스는 중지하지 않았습니다.", timeout_seconds=timeout)
    except OSError as exc:
        return result(check, "error", "검사 프로세스를 시작하지 못했습니다.", error=str(exc)[:600])
    # Native libraries can emit stdout despite Python redirect_stdout.
    for line in reversed(completed.stdout.splitlines()):
        try:
            data = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and data.get("check") == check and data.get("status") in ("observed", "review", "error"):
            if completed.returncode != 0 and data["status"] != "error":
                return result(check, "error", "검사 프로세스가 비정상 종료됐습니다.", returncode=completed.returncode)
            return data
    return result(check, "error", "검사 결과를 받지 못했습니다.", returncode=completed.returncode,
                  diagnostic=completed.stderr[-600:])


def main(argv=None):
    args = parser().parse_args(argv)
    if args._worker:
        if args.check == "all":
            return 2
        return worker(args)
    prompts = {"mic": "평소 목소리로 말해 주세요.", "speaker": "낮은 진폭의 확인음 2개가 들리는지 확인하세요.",
               "camera": "현재 장면의 프레임 통계만 확인합니다.", "pir": "센서 앞에서 움직였다가 벗어나 주세요. 예열/유지시간은 따로 고려하세요."}
    checks = CHECKS if args.check == "all" else (args.check,)
    results = []
    try:
        for check in checks:
            print(f"{LABELS[check]} 확인 중: {prompts[check]}", file=sys.stderr, flush=True)
            data = run_isolated(check, args)
            results.append(data)
            if not args.json:
                print(f"{LABELS[check]} [{data['status']}]: {data['message']}")
                print(json.dumps(data["measurements"], ensure_ascii=False, allow_nan=False))
    except KeyboardInterrupt:
        print("검사를 중단했습니다.", file=sys.stderr)
        if args.json:
            print(json.dumps({"checks": results, "interrupted": True}, ensure_ascii=False))
        return 130
    if args.json:
        print(json.dumps({"checks": results, "media_saved": False, "media_transmitted": False}, ensure_ascii=False, allow_nan=False))
    return 1 if any(item["status"] == "error" for item in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
