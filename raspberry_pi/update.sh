#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"
branch="$(git symbolic-ref --quiet --short HEAD || true)"
case "$branch" in
  main|JHJ) ;;
  *) echo "[error] Check out main or JHJ before updating." >&2; exit 1 ;;
esac
case "${1:---kiosk}" in
  --kiosk|--headless) ;;
  *) echo "Usage: bash raspberry_pi/update.sh [--kiosk|--headless]" >&2; exit 2 ;;
esac
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "[error] Tracked files have local changes. Back them up/reconcile them first."
  echo "Keep device settings in settings/assistant_profile.pi.local.json and keys in .env."
  git status --short
  exit 1
fi
git fetch --no-tags origin "refs/heads/$branch:refs/remotes/origin/$branch"
target="$(git rev-parse --verify "refs/remotes/origin/$branch^{commit}")"
if ! git merge-base --is-ancestor HEAD "$target"; then
  echo "[error] Cannot fast-forward $branch. Reconcile local commits first." >&2
  exit 1
fi
git merge --ff-only "$target"
exec bash "$ROOT/raspberry_pi/setup.sh" "$@"
