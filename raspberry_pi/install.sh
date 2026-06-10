#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)"; then
  :
else
  ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
cd "$ROOT"

echo "[1/6] MindMate Pi runtime install"
echo "  root: $ROOT"

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  if [ "$(git config --bool core.sparseCheckout || echo false)" = "true" ]; then
    echo "[2/6] Expanding sparse checkout to Pi runtime paths"
    git sparse-checkout set --stdin < "$ROOT/raspberry_pi/sparse-checkout.txt"
  else
    echo "[2/6] Sparse checkout is not enabled; keeping current checkout"
  fi
else
  echo "[2/6] Not a git checkout; skipping sparse checkout setup"
fi

echo "[3/6] Installing system audio/build packages"
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y \
    python3 python3-venv python3-pip \
    portaudio19-dev libasound2-dev libatlas-base-dev libgomp1 \
    git curl
else
  echo "  apt-get not found; install PortAudio/ALSA/Python packages manually."
fi

echo "[4/6] Creating Python virtual environment"
python3 -m venv "$ROOT/.venv-pi"
"$ROOT/.venv-pi/bin/python" -m pip install --upgrade pip wheel setuptools
"$ROOT/.venv-pi/bin/python" -m pip install -r "$ROOT/raspberry_pi/requirements-pi.txt"

echo "[5/6] Downloading Korean sherpa-onnx wakeword model if missing"
"$ROOT/.venv-pi/bin/python" "$ROOT/tools/download_korean_model.py"

echo "[6/6] Preparing .env"
if [ ! -f "$ROOT/.env" ]; then
  cp "$ROOT/raspberry_pi/.env.pi.example" "$ROOT/.env"
  echo "  created: $ROOT/.env"
  echo "  edit it before running: nano $ROOT/.env"
else
  echo "  existing .env kept"
fi

echo
echo "Done."
echo "Next:"
echo "  cd $ROOT/raspberry_pi"
echo "  nano ../.env"
echo "  bash check.sh"
echo "  bash run.sh"
