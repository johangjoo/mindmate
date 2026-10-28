"""Exercise the real kiosk bridge without a microphone, API calls or DB writes."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ui_bridge import KioskBridge


async def main() -> None:
    ui = KioskBridge()
    await ui.start()
    print(f"Offline kiosk integration preview: http://127.0.0.1:{ui.port}", flush=True)
    print("Simulated states only; no microphone, API or database access. Ctrl+C stops.", flush=True)
    phases = ("idle", "listening", "thinking", "speaking", "saving")
    started = time.monotonic()
    try:
        while True:
            if requested := ui.take_character_request():
                ui.activate_character(requested)
            phase = phases[int((time.monotonic() - started) / 4) % len(phases)]
            ui.update(mode=phase, notice="연동 테스트 · 실제 대화가 아닌 상태 미리보기입니다.")
            await asyncio.sleep(0.1)
    finally:
        await ui.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
