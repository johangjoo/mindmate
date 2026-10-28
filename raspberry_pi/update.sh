#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"
if [ "$(git branch --show-current)" != JHJ ]; then
  echo "[error] Switch to JHJ first. No branch or local files were changed."
  exit 1
fi
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "[error] Tracked files have local changes. Back them up/reconcile them first."
  echo "Keep device settings in settings/assistant_profile.pi.local.json and keys in .env."
  git status --short
  exit 1
fi
git fetch origin JHJ
git merge --ff-only origin/JHJ
exec bash "$ROOT/raspberry_pi/setup.sh" "$@"
