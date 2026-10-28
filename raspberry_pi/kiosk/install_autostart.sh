#!/usr/bin/env bash
# 부팅 시 [음성 프로세스]와 [화면 앱]을 자동으로 함께 실행하도록 설치한다.
#
#  1) 음성:  systemd --user 서비스 (mindmate-voice.service)  ← 오디오/재시작 자동
#  2) 화면:  Chromium 키오스크 autostart (컴포지터 자동 감지)
#  3) 부팅:  데스크톱 자동로그인 + 화면 블랭킹 해제
#
# 사용(라즈베리파이에서):  bash raspberry_pi/kiosk/install_autostart.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"       # .../raspberry_pi/kiosk
if ROOT="$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)"; then
  :
else
  ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
fi
USER_NAME="$(whoami)"
KIOSK_SH="$SCRIPT_DIR/chromium_kiosk.sh"
if [ "$(id -u)" = 0 ]; then
  echo "[error] Run without sudo, as the desktop user."
  exit 1
fi
case "$ROOT" in *[[:space:]%]*) echo "[error] Install path must not contain whitespace or %."; exit 1;; esac
systemctl --user show-environment >/dev/null

echo "== MindMate 부팅 자동실행 설치 =="
echo "  repo root : $ROOT"
echo "  user      : $USER_NAME"
chmod +x "$KIOSK_SH" "$SCRIPT_DIR/detect_env.sh" 2>/dev/null || true

# ── 0) 사전 점검 ────────────────────────────────────────────────
[ -x "$ROOT/.venv-pi/bin/python" ] || { echo "[error] .venv-pi 없음. 먼저: cd raspberry_pi && bash install.sh"; exit 1; }
[ -f "$ROOT/.env" ] || { echo "[error] .env 없음. raspberry_pi/README.md 참고"; exit 1; }
if ! command -v chromium-browser >/dev/null 2>&1 && ! command -v chromium >/dev/null 2>&1; then
  echo "[error] chromium 없음.  sudo apt install -y chromium-browser"; exit 1
fi

# ── 1) 음성 프로세스: systemd --user 서비스 ─────────────────────
AUDIO_AFTER=""
if command -v pipewire >/dev/null 2>&1; then
  AUDIO_AFTER="pipewire.service pipewire-pulse.service wireplumber.service"
elif command -v pulseaudio >/dev/null 2>&1; then
  AUDIO_AFTER="pulseaudio.service"
fi

USER_SD_DIR="$HOME/.config/systemd/user"
mkdir -p "$USER_SD_DIR"
cat > "$USER_SD_DIR/mindmate-voice.service" <<EOF
[Unit]
Description=MindMate Voice Client (user session)
After=$AUDIO_AFTER
Wants=$AUDIO_AFTER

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

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable mindmate-voice.service
echo "[ok] mindmate-voice.service (user) 등록"

# 이전 시스템 서비스와 함께 실행하면 두 프로세스가 마이크/8766을 점유한다.
if systemctl is-enabled --quiet mindmate-pi.service 2>/dev/null || systemctl is-active --quiet mindmate-pi.service 2>/dev/null; then
  sudo systemctl disable --now mindmate-pi.service
  echo "[ok] 이전 mindmate-pi.service를 사용자 서비스로 전환"
fi

# 로그인 전에도 사용자 서비스가 부팅 시 시작되도록 linger 허용
sudo loginctl enable-linger "$USER_NAME" || true

# ── 2) 화면 앱: Chromium 키오스크 autostart (컴포지터 자동 감지) ──
COMPOSITOR="xdg"
if pgrep -x labwc >/dev/null 2>&1; then
  COMPOSITOR="labwc"
elif pgrep -x wayfire >/dev/null 2>&1; then
  COMPOSITOR="wayfire"
elif pgrep -x labwc >/dev/null 2>&1 || [ -d "$HOME/.config/labwc" ] || command -v labwc >/dev/null 2>&1; then
  COMPOSITOR="labwc"
elif pgrep -x lxsession >/dev/null 2>&1 || pgrep -x Xorg >/dev/null 2>&1; then
  COMPOSITOR="lxde"
fi
echo "  compositor: $COMPOSITOR"

case "$COMPOSITOR" in
  wayfire)
    INI="$HOME/.config/wayfire.ini"
    touch "$INI"
    grep -q "^\[autostart\]" "$INI" || printf '\n[autostart]\n' >> "$INI"
    sed -i '/^mindmate_kiosk[[:space:]]*=/d' "$INI"
    awk -v line="mindmate_kiosk = $KIOSK_SH" '
      { print }
      /^\[autostart\]/ && !done { print line; done=1 }
    ' "$INI" > "$INI.tmp" && mv "$INI.tmp" "$INI"
    TARGET="$INI"
    ;;
  labwc)
    TARGET="$HOME/.config/labwc/autostart"
    mkdir -p "$(dirname "$TARGET")"
    touch "$TARGET"
    cp -p "$TARGET" "$TARGET.mindmate-backup-$(date +%Y%m%d%H%M%S)"
    sed -i '\#chromium_kiosk.sh#d' "$TARGET"
    # Migrate the original standalone MindMate display, preserving its files.
    sed -i '\#kiosk_display/start_kiosk.sh#d' "$TARGET"
    echo "$KIOSK_SH &" >> "$TARGET"
    chmod +x "$TARGET" || true
    ;;
  lxde)
    TARGET="$HOME/.config/lxsession/LXDE-pi/autostart"
    mkdir -p "$(dirname "$TARGET")"
    touch "$TARGET"
    sed -i '\#chromium_kiosk.sh#d' "$TARGET"
    echo "@$KIOSK_SH" >> "$TARGET"
    ;;
  *)
    TARGET="$HOME/.config/autostart/mindmate-kiosk.desktop"
    mkdir -p "$(dirname "$TARGET")"
    cat > "$TARGET" <<EOF
[Desktop Entry]
Type=Application
Name=MindMate Kiosk
Exec=$KIOSK_SH
X-GNOME-Autostart-enabled=true
EOF
    ;;
esac
echo "[ok] 화면 자동실행 등록: $TARGET"

# ── 3) 부팅을 데스크톱 자동로그인으로 + 화면 블랭킹 해제 ─────────
if command -v raspi-config >/dev/null 2>&1; then
  sudo raspi-config nonint do_boot_behaviour B4 || true   # B4 = Desktop Autologin
  sudo raspi-config nonint do_blanking 1 || true          # 화면 블랭킹 끄기
  echo "[ok] 데스크톱 자동로그인 + 화면 블랭킹 해제"
else
  echo "[warn] raspi-config 없음: 자동로그인/블랭킹은 수동 설정 필요"
fi

cat <<EOF

== 설치 완료 ==
지금 음성만 바로 확인:   systemctl --user start mindmate-voice.service
음성 로그 보기:          journalctl --user -u mindmate-voice.service -f
화면만 바로 확인:        $KIOSK_SH
전부 자동으로 함께 뜸:   sudo reboot
EOF
