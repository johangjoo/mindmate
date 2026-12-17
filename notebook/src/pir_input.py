"""Read a Pi PIR input for the kiosk indicator without configuring GPIO pins."""
from __future__ import annotations

import asyncio
import re
import subprocess


def read_pir_level(pin: int) -> bool:
    if type(pin) is not int or not 0 <= pin <= 27:
        raise ValueError("PIR pin must be a header BCM GPIO number (0..27)")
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
        while True:
            try:
                detected = await asyncio.to_thread(reader, pin)
                if type(detected) is not bool:
                    raise ValueError("Invalid PIR reading")
                state = "motion" if detected else "clear"
            except (OSError, ValueError, subprocess.SubprocessError):
                state = "error"
            ui.update(pir=state)
            await asyncio.sleep(interval if state != "error" else max(1, interval))
    finally:
        ui.update(pir="off")
