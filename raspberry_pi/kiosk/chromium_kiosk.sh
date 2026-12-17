#!/usr/bin/env bash
# 음성 프로세스가 제공하는 화면을 Chromium 전체화면으로 띄운다.
# 부팅 시 컴포지터 autostart 가 이 스크립트를 호출한다. 직접 실행해서 확인해도 된다.
set -u

INDEX="http://127.0.0.1:8766/"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# A previous kiosk login entry can remain after setup.sh --headless.
check_enabled() {
  "$ROOT/.venv-pi/bin/python" -B "$SCRIPT_DIR/prepare_display.py" --check-enabled || exit 0
}
check_enabled
# Repeated setup/login must not create duplicate kiosk windows.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/mindmate-kiosk-$(id -u).lock"
flock -n 9 || exit 0

if command -v chromium-browser >/dev/null 2>&1; then
  CHROME=chromium-browser
elif command -v chromium >/dev/null 2>&1; then
  CHROME=chromium
else
  echo "[error] chromium 이 없습니다. sudo apt install -y chromium-browser" >&2
  exit 1
fi

# 부팅 직후 그래픽 세션과 음성 서비스가 준비될 때까지 대기한다.
sleep 5
"$ROOT/.venv-pi/bin/python" "$SCRIPT_DIR/prepare_display.py"
until curl --fail --silent --max-time 2 "$INDEX" >/dev/null; do
  sleep 2
  check_enabled
done

"$CHROME" \
  --user-data-dir="$HOME/.config/mindmate-chromium" \
  --password-store=basic \
  --kiosk \
  --start-fullscreen \
  --noerrdialogs \
  --disable-infobars \
  --incognito \
  --no-first-run \
  --disable-session-crashed-bubble \
  --disable-features=Translate \
  --check-for-update-interval=31536000 \
  --overscroll-history-navigation=0 \
  "$INDEX"
