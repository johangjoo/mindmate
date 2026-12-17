#!/usr/bin/env bash
# Complete setup, rerunnable without replacing credentials or device settings.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
MODE="${1:---kiosk}"
case "$MODE" in --kiosk|--headless) ;; *) echo "Usage: bash raspberry_pi/setup.sh [--kiosk|--headless]"; exit 2;; esac

bash "$SCRIPT_DIR/install.sh"
if [ "$MODE" = --kiosk ] && ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
  if apt-cache show chromium >/dev/null 2>&1; then
    sudo apt-get install -y chromium
  else
    sudo apt-get install -y chromium-browser
  fi
fi
"$ROOT/.venv-pi/bin/python" "$SCRIPT_DIR/configure.py" "$MODE"
bash "$SCRIPT_DIR/check.sh" --network
if [ "$MODE" = --kiosk ]; then
  bash "$SCRIPT_DIR/kiosk/install_autostart.sh"
  systemctl --user restart mindmate-voice.service
  if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    nohup bash "$SCRIPT_DIR/kiosk/chromium_kiosk.sh" >"$ROOT/logs/kiosk.log" 2>&1 </dev/null &
  else
    echo "[screen] Kiosk will open at the next desktop login. Reboot when ready."
  fi
else
  bash "$SCRIPT_DIR/install_systemd_service.sh"
  sudo systemctl restart mindmate-pi.service
fi
echo "[done] Setup applied. Use the configured wake phrase to begin."
