"""Read PIR input; explicitly opted-in Pi startup may prepare an unused pin."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess


def _validate_pin(pin: int) -> None:
    if type(pin) is not int or not 0 <= pin <= 27:
        raise ValueError("PIR pin must be a header BCM GPIO number (0..27)")


def prepare_pir_input(pin: int) -> None:
    """Only a pin reported as `none` may be changed; preserve all active uses."""
    _validate_pin(pin)
    result = subprocess.run(
        ["pinctrl", "get", str(pin)], capture_output=True, text=True,
        check=True, timeout=1,
    )
    match = re.search(rf"^\s*{pin}:\s+(\w+)\b", result.stdout)
    mode = match.group(1) if match else None
    if mode == "ip":
        return
    # The Pi 5 pinctrl build abbreviates the inactive GPIO27 mode to "no".
    # Require the complete inactive report, including the pin and function.
    inactive_gpio27 = pin == 27 and re.fullmatch(
        r"27:\s+no\s+pd\s*\|\s*--\s*//\s*GPIO27\s*=\s*none", result.stdout.strip()
    )
    if mode != "none" and not inactive_gpio27:
        raise ValueError("PIR pin is already in use or its mode is unknown")
    subprocess.run(
        ["pinctrl", "set", str(pin), "ip", "pd"], capture_output=True, text=True,
        check=True, timeout=1,
    )


def read_pir_level(pin: int) -> bool:
    _validate_pin(pin)
    result = subprocess.run(
        ["pinctrl", "get", str(pin)], capture_output=True, text=True,
        check=True, timeout=1,
    )
    # Only report configured inputs. An output or alternate function is not a
    # sensor signal; never silently reconfigure a pin used by another device.
    match = re.search(rf"^\s*{pin}:\s+ip\b[^|]*\|\s*(hi|lo)\b", result.stdout)
    if match is None:
        raise ValueError("PIR pin is not a readable GPIO input")
    return match.group(1) == "hi"


async def watch_pir(ui, pin: int = 27, *, reader=read_pir_level, interval: float = .2) -> None:
    """Publish live movement level only; no camera, dialogue or presence gating."""
    ui.update(pir="starting")
    try:
        configure = (os.getenv('MINDMATE_PROFILE', '').strip().lower() == 'pi'
                     and os.getenv('MINDMATE_PIR_CONFIGURE_INPUT', '').strip().lower() == 'true')
        if configure:
            try:
                await asyncio.to_thread(prepare_pir_input, pin)
            except (OSError, ValueError, subprocess.SubprocessError):
                ui.update(pir="error", pir_notice="PIR 입력 설정 실패 · 배선과 GPIO 사용 상태 확인")
                # Never repeat the write automatically. Subsequent reads can
                # recover if the pin is safely configured outside this task.
                await asyncio.sleep(max(1, interval))
        while True:
            try:
                detected = await asyncio.to_thread(reader, pin)
                if type(detected) is not bool:
                    raise ValueError("Invalid PIR reading")
                state = "motion" if detected else "clear"
                notice = ""
            except (OSError, ValueError, subprocess.SubprocessError):
                state = "error"
                notice = "PIR 입력 확인 실패 · 배선과 GPIO 사용 상태 확인"
            ui.update(pir=state, pir_notice=notice)
            await asyncio.sleep(interval if state != "error" else max(1, interval))
    finally:
        ui.update(pir="off")
