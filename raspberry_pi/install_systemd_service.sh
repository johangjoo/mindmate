#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)"; then
  :
else
  ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
SERVICE_NAME="mindmate-pi.service"
SERVICE_PATH="/etc/systemd/system/$SERVICE_NAME"
if [ "$(id -u)" = 0 ]; then
  echo "[error] Run without sudo, as the Pi user."
  exit 1
fi
case "$ROOT" in *[[:space:]%]*) echo "[error] Install path must not contain whitespace or %."; exit 1;; esac

if [ ! -x "$ROOT/.venv-pi/bin/python" ]; then
  echo "[error] .venv-pi not found. Run install.sh first."
  exit 1
fi

echo "[systemd] installing $SERVICE_NAME"
if systemctl --user is-enabled --quiet mindmate-voice.service 2>/dev/null || systemctl --user is-active --quiet mindmate-voice.service 2>/dev/null; then
  systemctl --user disable --now mindmate-voice.service
fi
sudo tee "$SERVICE_PATH" >/dev/null <<EOF
[Unit]
Description=MindMate Raspberry Pi Realtime Client
After=network-online.target sound.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT
EnvironmentFile=$ROOT/.env
Environment=MINDMATE_PROFILE=pi
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONPATH=$ROOT:$ROOT/src
ExecStart=$ROOT/.venv-pi/bin/python $ROOT/src/main.py
Restart=on-failure
RestartSec=5
KillSignal=SIGINT
TimeoutStopSec=960
User=$USER

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"

echo "Installed."
echo "Start:   sudo systemctl start $SERVICE_NAME"
echo "Status:  sudo systemctl status $SERVICE_NAME"
echo "Logs:    journalctl -u $SERVICE_NAME -f"
