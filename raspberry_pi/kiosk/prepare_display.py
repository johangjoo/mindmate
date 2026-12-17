"""Optional Wayland panel rotation, configured locally in .env."""
from pathlib import Path
import shutil
import subprocess
import sys
import time

from dotenv import dotenv_values


def main():
    values = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
    if "--check-enabled" in sys.argv:
        enabled = (values.get("MINDMATE_UI_ENABLED", "true") or "").strip().lower()
        return 0 if enabled in {"1", "true", "yes", "on"} else 1
    output = values.get("MINDMATE_DISPLAY_OUTPUT")
    transform = values.get("MINDMATE_DISPLAY_TRANSFORM", "normal")
    if not output:
        return
    if transform not in {"normal", "90", "180", "270", "flipped", "flipped-90", "flipped-180", "flipped-270"}:
        print("[display] Invalid MINDMATE_DISPLAY_TRANSFORM")
        return
    if not shutil.which("wlr-randr"):
        print("[display] Rotation requires wlr-randr and a Wayland desktop")
        return
    # The Pi 5 accepts the display on either connector. Keep the requested
    # rotation when the only connected DSI output moved to the other socket.
    for _ in range(6):
        listing = subprocess.run(["wlr-randr"], capture_output=True, text=True, timeout=5)
        connected = [line.split()[0] for line in listing.stdout.splitlines()
                     if line and not line[0].isspace() and line.startswith('DSI-')]
        if output not in connected and len(connected) == 1:
            output = connected[0]
        if output not in connected:
            time.sleep(1)
            continue
        result = subprocess.run(["wlr-randr", "--output", output, "--transform", transform],
                                capture_output=True, timeout=5)
        if result.returncode == 0:
            return
        time.sleep(1)
    print("[display] Could not apply panel rotation; check output name with wlr-randr")


if __name__ == "__main__":
    raise SystemExit(main())
