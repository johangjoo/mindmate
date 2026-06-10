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

if [ ! -x "$ROOT/.venv-pi/bin/python" ]; then
  echo "[error] .venv-pi not found. Run install.sh first."
  exit 1
fi

echo "[systemd] installing $SERVICE_NAME"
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
Environment=PYTHONPATH=$ROOT:$ROOT/src
ExecStart=$ROOT/.venv-pi/bin/python $ROOT/src/main.py
Restart=on-failure
RestartSec=5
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
