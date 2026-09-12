#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXPERIMENT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNTIME_ROOT="${MINDMATE_COSYVOICE_RUNTIME:-$HOME/.local/share/mindmate/cosyvoice3}"
SOURCE_DIR="${COSYVOICE_SOURCE_DIR:-$RUNTIME_ROOT/CosyVoice}"
VENV_DIR="${COSYVOICE_VENV_DIR:-$RUNTIME_ROOT/.venv}"
SOURCE_COMMIT="074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc"

mkdir -p "$RUNTIME_ROOT"

if [[ ! -d "$SOURCE_DIR/.git" ]]; then
  git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git "$SOURCE_DIR"
fi

git -C "$SOURCE_DIR" fetch origin "$SOURCE_COMMIT" --depth 1
git -C "$SOURCE_DIR" checkout --detach "$SOURCE_COMMIT"
git -C "$SOURCE_DIR" submodule update --init --recursive

python3.10 -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install --upgrade pip "setuptools<81" wheel
"$VENV_DIR/bin/python" -m pip install \
  torch==2.8.0 torchaudio==2.8.0 \
  --index-url https://download.pytorch.org/whl/cu128

FILTERED_REQUIREMENTS="$RUNTIME_ROOT/requirements.inference.txt"
grep -Ev '^(--extra-index-url https://download.pytorch|torch==|torchaudio==|deepspeed==|tensorrt|openai-whisper==)' \
  "$SOURCE_DIR/requirements.txt" > "$FILTERED_REQUIREMENTS"

"$VENV_DIR/bin/python" -m pip install numpy==1.26.4 cython
"$VENV_DIR/bin/python" -m pip install -r "$FILTERED_REQUIREMENTS"
"$VENV_DIR/bin/python" -m pip install tiktoken
"$VENV_DIR/bin/python" -m pip install --no-deps openai-whisper==20250625
"$VENV_DIR/bin/python" -m pip install -r "$EXPERIMENT_DIR/requirements-blackwell.txt"

MINDMATE_COSYVOICE_RUNTIME="$RUNTIME_ROOT" \
  "$VENV_DIR/bin/python" "$EXPERIMENT_DIR/download_model.py"

printf '%s\n' "$RUNTIME_ROOT" > "$EXPERIMENT_DIR/.runtime_path"
echo "CosyVoice runtime ready: $RUNTIME_ROOT"
