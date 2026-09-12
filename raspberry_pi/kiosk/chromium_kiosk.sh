#!/usr/bin/env bash
# 디스플레이 앱(display/index.html)을 Chromium 전체화면(키오스크)으로 띄운다.
# 부팅 시 컴포지터 autostart 가 이 스크립트를 호출한다. 직접 실행해서 확인해도 된다.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INDEX="file://$SCRIPT_DIR/display/index.html"

if command -v chromium-browser >/dev/null 2>&1; then
  CHROME=chromium-browser
elif command -v chromium >/dev/null 2>&1; then
  CHROME=chromium
else
  echo "[error] chromium 이 없습니다. sudo apt install -y chromium-browser" >&2
  exit 1
fi

# 부팅 직후 컴포지터/디스플레이가 뜨기 전 실행되는 레이스를 피하려고 잠깐 대기
sleep 5

exec "$CHROME" \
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
