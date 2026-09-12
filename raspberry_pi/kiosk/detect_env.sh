#!/usr/bin/env bash
# 라즈베리파이 자동실행 셋업 전, 환경을 한 번에 확인하는 읽기 전용 점검 스크립트.
# 아무것도 변경하지 않는다. 출력 전체를 복사해서 전달하면 버전에 맞는
# 자동실행/서비스 파일을 만들 수 있다.
#
# 사용:  bash raspberry_pi/detect_env.sh

sep() { printf '\n──────── %s ────────\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }

sep "OS / 모델"
if [ -r /etc/os-release ]; then
  . /etc/os-release
  echo "OS       : ${PRETTY_NAME:-unknown}"
  echo "codename : ${VERSION_CODENAME:-unknown}"
fi
echo "kernel   : $(uname -srm)"
if [ -r /proc/device-tree/model ]; then
  echo "model    : $(tr -d '\0' </proc/device-tree/model)"
fi

sep "사용자 / 경로"
echo "user     : $(whoami)"
echo "home     : $HOME"
echo "uid      : $(id -u)"
if ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel 2>/dev/null)"; then
  echo "repo root: $ROOT"
else
  echo "repo root: (git 아님) $(cd "$(dirname "$0")/.." && pwd)"
fi
echo "venv-pi  : $([ -x "${ROOT:-..}/.venv-pi/bin/python" ] && echo 있음 || echo 없음)"

sep "부팅 / 세션 유형"
echo "default target : $(systemctl get-default 2>/dev/null)"
echo "session type   : ${XDG_SESSION_TYPE:-n/a}   (wayland=Wayland, x11=X11)"
echo "current desktop: ${XDG_CURRENT_DESKTOP:-n/a}"
echo "-- 자동로그인 흔적 --"
ls /etc/systemd/system/getty@tty1.service.d/autologin.conf 2>/dev/null && echo "  (콘솔 자동로그인 설정 존재)"
grep -RIl "autologin" /etc/lightdm/ 2>/dev/null | sed 's/^/  lightdm: /'
[ -f /etc/lightdm/lightdm.conf ] && grep -E "autologin-user" /etc/lightdm/lightdm.conf 2>/dev/null | sed 's/^/  /'

sep "컴포지터 / 그래픽 세션 (실행 중인 것)"
for p in wayfire labwc weston sway Xorg X lxsession openbox mutter wf-panel-pi; do
  pgrep -x "$p" >/dev/null 2>&1 && echo "  실행중: $p"
done
echo "-- autostart 설정 위치 존재 여부 --"
for f in \
  "$HOME/.config/wayfire.ini" \
  "$HOME/.config/labwc/autostart" \
  "$HOME/.config/lxsession/LXDE-pi/autostart" \
  "$HOME/.config/autostart" \
  "/etc/xdg/labwc/autostart" \
  "/etc/xdg/lxsession/LXDE-pi/autostart"; do
  [ -e "$f" ] && echo "  있음: $f" || echo "  없음: $f"
done

sep "Chromium 실행 파일"
for b in chromium-browser chromium; do
  if have "$b"; then
    echo "  $b -> $(command -v "$b")   버전: $("$b" --version 2>/dev/null | head -1)"
  else
    echo "  $b : 없음"
  fi
done

sep "오디오 스택"
echo "pipewire   : $(have pipewire && echo 있음 || echo 없음)"
echo "pulseaudio : $(have pulseaudio && echo 있음 || echo 없음)"
if have pactl; then
  echo "-- pactl info --"
  pactl info 2>/dev/null | grep -E "Server Name|Default Sink|Default Source" | sed 's/^/  /'
fi

sep "재생 장치 (aplay -l)"
have aplay && aplay -l 2>/dev/null | grep -E "^card" | sed 's/^/  /' || echo "  aplay 없음"

sep "녹음 장치 (arecord -l)"
have arecord && arecord -l 2>/dev/null | grep -E "^card" | sed 's/^/  /' || echo "  arecord 없음"

sep "화면 블랭킹 / 절전"
echo "  (참고: 커서 숨김은 앱 CSS에서 처리됨. 블랭킹은 raspi-config 또는 컴포지터 설정)"

printf '\n== 점검 완료. 위 출력 전체를 복사해서 전달하세요. ==\n'
