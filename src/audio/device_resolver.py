from __future__ import annotations

from typing import Literal

import sounddevice as sd


DeviceKind = Literal["input", "output"]


def resolve_device(device: int | str | None, kind: DeviceKind) -> int | str | None:
    if device is None or isinstance(device, int):
        return device

    raw = device.strip()
    if not raw:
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
