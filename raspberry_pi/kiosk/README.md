# MindMate 키오스크 (라즈베리파이 화면 + 부팅 자동실행)

라즈베리파이 터치스크린에 캐릭터 화면을 상시 띄우고, **부팅 시 [음성 프로세스]와
[화면 앱]을 자동으로 함께 실행**하기 위한 폴더입니다. 라즈베리파이 관련은 전부 여기에 모여 있습니다.

```
raspberry_pi/kiosk/
├── display/              화면 앱 (정적 웹, Chromium으로 표시) — 상세는 display/README.md
├── chromium_kiosk.sh     Chromium 전체화면 실행 (autostart 가 호출, 직접 실행도 가능)
├── install_autostart.sh  부팅 자동실행 한 방 설치
├── detect_env.sh         환경 점검(읽기 전용, 아무것도 안 바꿈)
└── README.md             (이 파일)
```

## 자동실행 구조

```
전원 ON
 └─ 데스크톱 자동로그인 → 사용자 세션 시작
      ├─ mindmate-voice.service (systemd --user)  … 음성 프로세스, 오디오/재시작 자동
      └─ Chromium --kiosk (컴포지터 autostart)     … 화면 앱 전체화면
```

- **음성**은 화면이 필요 없지만 오디오가 사용자 세션에 묶여 있어 `systemd --user` 서비스로 실행.
- **화면**은 그래픽 세션 안에서만 떠서 컴포지터 autostart(wayfire/labwc/LXDE)에 등록.
- 둘 다 자동로그인된 사용자 세션이 트리거 → 결과적으로 "부팅 시 동시 실행".

## 사전 조건

먼저 `raspberry_pi/install.sh` 로 `.venv-pi`, `.env`, wakeword 모델이 준비돼 있어야 합니다.
Chromium 필요:

```bash
sudo apt install -y chromium-browser
```

## 설치 순서 (라즈베리파이에서)

```bash
cd ~/mindmate-pi && git pull origin JHJ
```

```bash
bash raspberry_pi/kiosk/detect_env.sh      # (선택) 환경 점검. 문제 있으면 출력 공유
```

```bash
bash raspberry_pi/kiosk/install_autostart.sh
```

```bash
sudo reboot
```

재부팅하면 음성 프로세스와 화면 앱이 자동으로 함께 뜹니다.

## 확인 / 디버깅

```bash
# 화면 앱만 눈으로 (데스크톱 세션 안에서)
bash raspberry_pi/kiosk/chromium_kiosk.sh

# 음성 서비스 상태 / 로그 / 수동 제어
systemctl --user status mindmate-voice.service
journalctl --user -u mindmate-voice.service -f
systemctl --user start mindmate-voice.service
systemctl --user stop  mindmate-voice.service
```

## 마이크 / 스피커 자동 경로

프로필 `settings/assistant_profile.pi.json` 의 `input_device` / `output_device` 가
`"default"` 라서, 사용자 세션의 기본 오디오 장치를 자동으로 사용합니다.
USB 마이크/스피커가 유일한 장치면 그대로 잡힙니다.

장치 순서가 흔들려서 잘못 잡히면, 프로필에 장치 이름 일부만 넣으면 됩니다
(예: `"input_device": "USB"`). `src/audio/device_resolver.py` 가 이름으로 찾아줍니다.
장치 이름 확인:

```bash
bash raspberry_pi/list_audio_devices.sh
```

## 자동실행 해제

```bash
systemctl --user disable mindmate-voice.service   # 음성 자동시작 해제
# 화면: 설치 로그에 표시된 compositor autostart 항목(파일)에서 mindmate 줄 삭제
```

## 개발용으로 화면만 (PC/Pi, 서버 방식)

```bash
python3 -m http.server 8080 --directory raspberry_pi/kiosk/display
```

→ 브라우저에서 `http://localhost:8080`
