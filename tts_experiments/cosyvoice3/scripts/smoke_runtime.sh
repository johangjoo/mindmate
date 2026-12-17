#!/usr/bin/env bash
set -euo pipefail

EXPERIMENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_ROOT="${MINDMATE_COSYVOICE_RUNTIME:-$HOME/.local/share/mindmate/cosyvoice3}"
PYTHON="$RUNTIME_ROOT/.venv/bin/python"

cd "$EXPERIMENT_DIR"
"$PYTHON" check_environment.py
"$PYTHON" synthesize.py --output outputs/smoke.wav
