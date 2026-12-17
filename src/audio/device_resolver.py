from __future__ import annotations

import re
from typing import Literal

import sounddevice as sd


DeviceKind = Literal["input", "output"]


def resolve_device(device: int | str | None, kind: DeviceKind) -> int | str | None:
    if device is None or isinstance(device, int):
        return device

    raw = device.strip()
    if not raw:
        return None
    if raw.lower() in {"default", "system", "system-default"}:
        return None

    normalized = raw.lower()
    normalized_hw = normalized.replace("plughw:", "hw:")

    try:
        devices = sd.query_devices()
    except Exception:
        return raw

    best_partial_match: int | None = None

    for index, entry in enumerate(devices):
        if kind == "input" and int(entry["max_input_channels"]) <= 0:
            continue
        if kind == "output" and int(entry["max_output_channels"]) <= 0:
            continue

        name = str(entry["name"]).lower()

        if normalized == name or normalized_hw == name:
            return index

        if normalized in name or normalized_hw in name:
            return index

        if raw.lower() in name:
            best_partial_match = index

    if best_partial_match is not None:
        return best_partial_match

    return raw


def resolve_compatible_device(
    device: int | str | None,
    kind: DeviceKind,
    samplerate: int,
    channels: int,
    dtype: str = "int16",
) -> int | str | None:
    resolved = resolve_device(device, kind)
    candidates = build_candidate_order(device, resolved, kind)

    checker = sd.check_input_settings if kind == "input" else sd.check_output_settings

    for candidate in candidates:
        try:
            checker(
                device=candidate,
                channels=channels,
                dtype=dtype,
                samplerate=samplerate,
            )
            return candidate
        except Exception:
            continue

    return resolved


def build_candidate_order(
    requested: int | str | None,
    resolved: int | str | None,
    kind: DeviceKind,
) -> list[int | str | None]:
    candidates: list[int | str | None] = []
    seen: set[int | str | None] = set()

    def add(candidate: int | str | None) -> None:
        if candidate in seen:
            return
        seen.add(candidate)
        candidates.append(candidate)

    add(resolved)

    try:
        devices = sd.query_devices()
    except Exception:
        return candidates

    relevant_indices = [
        int(entry["index"])
        for entry in devices
        if (
            kind == "input"
            and int(entry["max_input_channels"]) > 0
            or kind == "output"
            and int(entry["max_output_channels"]) > 0
        )
    ]

    if isinstance(requested, str):
        requested_lower = requested.lower()
        requested_hw = requested_lower.replace("plughw:", "hw:")

        # `hw:2,0` 같은 토큰을 우선 단서로 사용한다.
        hw_tokens = []
        match = re.search(r"(?:plug)?hw:(\d+,\d+)", requested_lower)
        if match:
            hw_tokens.append(f"hw:{match.group(1)}")
            hw_tokens.append(match.group(1))

        preferred = []
        secondary = []
        fallback = []

        for index in relevant_indices:
            name = str(devices[index]["name"]).lower()

            if requested_hw in name or requested_lower in name:
                preferred.append(index)
            elif any(token in name for token in hw_tokens):
                preferred.append(index)
            elif "sysdefault" in name or "default" in name:
                secondary.append(index)
            else:
                fallback.append(index)

        for index in preferred + secondary + fallback:
            add(index)
    else:
        for index in relevant_indices:
            add(index)

    return candidates
