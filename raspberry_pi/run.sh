#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)"; then
  :
else
  ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
cd "$ROOT"

if [ ! -x "$ROOT/.venv-pi/bin/python" ]; then
  echo "[error] .venv-pi not found. Run: cd raspberry_pi && bash install.sh"
  exit 1
fi

if [ ! -f "$ROOT/.env" ]; then
  echo "[error] .env not found. Copy raspberry_pi/.env.pi.example to .env and fill it."
  exit 1
fi

export MINDMATE_PROFILE="${MINDMATE_PROFILE:-pi}"
export PYTHONPATH="$ROOT:$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

exec "$ROOT/.venv-pi/bin/python" "$ROOT/src/main.py"
