# Raspberry Pi 설치와 업데이트

`JHJ`의 최신 음성·터치 화면 클라이언트를 설치합니다. Pi는 호출어 감지, 마이크·스피커,
Realtime 연결과 화면을 실행합니다. 기억 API/PostgreSQL은 기존 PC/서버에서,
CosyVoice를 선택하면 합성은 GPU 서버에서 실행합니다.

64비트 Raspberry Pi OS, Python 3.11 이상, 네트워크, 마이크·스피커가 필요합니다.
화면 자동실행에는 데스크톱과 Chromium이 필요합니다. **데스크톱 사용자로 실행하며 명령 앞에 sudo를 붙이지 않습니다.**
설치기가 필요한 시스템 패키지에만 sudo를 사용합니다.
비공개 저장소를 받으려면 먼저 GitHub 인증 또는 저장소 읽기 전용 SSH deploy key가 필요합니다.
이미 설정된 Pi의 인증과 origin 주소는 업데이트할 때 유지됩니다.

## 처음 설치

```bash
git clone --filter=blob:none --sparse --branch JHJ https://github.com/johangjoo/mindmate.git ~/mindmate
cd ~/mindmate
git sparse-checkout set raspberry_pi
bash raspberry_pi/setup.sh
```

설치기가 필요한 소스 폴더, 시스템 패키지, `.venv-pi`, 한국어 호출어 모델을 준비하고
설정이 없는 경우 터미널에서 아래 값을 묻습니다. 키 입력은 화면에 표시하지 않습니다.

- OpenAI API 키
- Pi에서 접속할 기억 서버 URL (예: `http://192.168.0.10:8000`)
- 기존 서버에 등록된 사용자 ID와 사용자 API 키

기존 `.env`에 유효한 값이 있으면 그대로 유지합니다. 새 사용자 계정은 자동으로 만들지 않습니다.
비대화식 SSH 설치에서는 `.env`에 위 값을 먼저 넣어야 합니다. 키를 Git에 올리지 않습니다.
초기 음성은 Realtime, 캐릭터는 study입니다. 기존에 선택한 음성 모드와 캐릭터는 유지합니다.

설정·모델·오디오·서버 인증 검사에 통과하면 음성 서비스를 바로 시작하고 부팅 자동실행을 등록합니다.
데스크톱 터미널이면 화면도 바로 열립니다. SSH로 설치하면 다음 데스크톱 로그인/재부팅 때 화면이 열립니다.
부팅 시 자동로그인 및 화면 꺼짐 방지를 설정합니다. 재부팅은 사용자가 준비됐을 때 `sudo reboot`로 실행합니다.

`setup.sh`는 여러 번 실행해도 키·장치 프로필을 덮어쓰지 않습니다. 키 없이 완전 무설정 실행은 불가능합니다.
패키지/모델만 준비하려면 기존 `bash raspberry_pi/install.sh`를 사용할 수 있습니다.
화면이 없는 장치의 신규 설치는 `bash raspberry_pi/setup.sh --headless`입니다.

## 기존 Pi 업데이트

이 설치기가 아직 없는 예전 checkout에서는 한 번:

```bash
cd ~/mindmate
git pull --ff-only origin JHJ
bash raspberry_pi/setup.sh
```

그 다음부터:

```bash
cd ~/mindmate
bash raspberry_pi/update.sh
```

업데이트는 `JHJ`만 fast-forward로 받고 설치·점검 후 음성 서비스를 재시작합니다.
대화를 종료하고 화면이 대기 상태가 된 뒤 업데이트하세요. 서비스 재시작은 진행 중 대화 저장을 보장하지 않습니다.
추적 파일에 로컬 수정이 있으면 중단합니다. 수정본을 별도로 백업하고 차이를 반영한 후 다시 실행하세요.
`git reset --hard`나 강제 덮어쓰기는 수행하지 않습니다.

기존 마이크/스피커 수정이 `settings/assistant_profile.pi.json`에 있다면 우선
`settings/assistant_profile.pi.local.json`에 복사해 보관하세요. 설치기는 로컬 프로필이 없을 때만 생성합니다.
이후 Pi는 로컬 프로필을 우선 읽습니다. `.env`, 로컬 프로필, 모델, 가상환경, 로그는 Git 업데이트 대상이 아닙니다.

## 오디오·화면·음성 선택

```bash
bash raspberry_pi/list_audio_devices.sh
nano settings/assistant_profile.pi.local.json
bash raspberry_pi/check.sh --network
```

기본 입력/출력은 사용자 세션의 `default`입니다. 장치를 바꾸려면 로컬 JSON의 `input_device`,
`output_device`에 장치 이름을 넣으세요. 호출어 마이크는 16 kHz 입력을 지원해야 합니다.
`check.sh`는 장치 열거뿐 아니라 실제 스트림 설정 호환성을 검사합니다.
`--network`는 사용자 인증 GET과 선택한 TTS의 health GET만 수행하며 대화 생성·추출·DB 재구축은 하지 않습니다.

CosyVoice를 쓰려면 `.env`를 다음처럼 설정하고 `setup.sh`를 다시 실행합니다.

```dotenv
MINDMATE_OUTPUT_MODE=cosyvoice_tts
MINDMATE_TTS_SERVER_URL=http://GPU-PC-IP:8765
```

Pi에서 `127.0.0.1`은 Pi 자신입니다. PC의 TTS/기억 서버에 직접 연결할 때는 PC 주소를 사용합니다.
GPU 서버 설치는 [CosyVoice 안내](../tts_experiments/cosyvoice3/README.md)를 참고하세요.

PC TTS가 loopback에만 열려 있으면 기존 SSH 인증으로 역방향 터널을 사용할 수 있습니다.
PC에서 `.venv\Scripts\python.exe tools/pi_tts_bridge.py --target USER@PI-IP`를 실행하고,
Pi의 `.env`에 `MINDMATE_TTS_SERVER_URL=http://127.0.0.1:18765`를 설정합니다.
이때 loopback 주소는 Pi에 열린 터널을 가리킵니다. 도우미는 SSH 단절 시 재접속하며 중복 실행을 막습니다.
실제 합성에는 PC의 CosyVoice 서버도 실행 중이어야 합니다. 도우미 자체가 GPU 서버를 시작하지는 않습니다.
Windows에서 상시 사용할 때는 작업 스케줄러가 이 도우미를 실행하도록 설정합니다.
현재 사용자로 로그온 시 실행, 1분마다 시작, 이미 실행 중이면 새 인스턴스 무시,
실행 시간 제한 없음으로 설정하면 도우미 자체가 종료되어도 복구할 수 있습니다.
실행 프로그램은 프로젝트의 `.venv\Scripts\pythonw.exe`, 인수는
`"프로젝트경로\tools\pi_tts_bridge.py" --target USER@PI-IP`, 작업 폴더는 프로젝트 루트입니다.
중지 상태를 유지하려면 작업을 사용 안 함으로 바꿉니다. 단순 중지는 다음 반복에서 다시 시작됩니다.


Wayland DSI 화면 회전이 필요한 경우 `wlr-randr`로 출력 이름을 확인하고 `.env`에 설정합니다.
예: `MINDMATE_DISPLAY_OUTPUT=DSI-2`, `MINDMATE_DISPLAY_TRANSFORM=90`.
기존 `kiosk_display/start_kiosk.sh`로 실행하던 labwc 화면은 자동실행 파일을 백업하고 새 화면으로 전환합니다.
기존 터치 보정과 화면 폴더는 보존합니다. 이미 떠 있는 옛 화면은 닫거나 재로그인하세요.

## 실행 상태와 복구

```bash
systemctl --user status mindmate-voice.service
journalctl --user -u mindmate-voice.service -n 60 --no-pager
systemctl --user restart mindmate-voice.service
```

`No journal files were found`가 나오면 다음으로 확인합니다.

```bash
sudo journalctl _SYSTEMD_USER_UNIT=mindmate-voice.service -n 60 --no-pager
```

화면 주소는 Pi 안의 `http://127.0.0.1:8766/`입니다. 대기 중 캐릭터 선택은 다음 대화에 적용되며,
대화 중 전환은 이전 캐릭터로 저장한 후 새 캐릭터로 연결합니다.
수동 실행하려면 서비스를 먼저 중지하고 `bash raspberry_pi/run.sh`를 실행하세요.
system 서비스 `mindmate-pi.service`와 사용자 음성 서비스가 중복 실행되지 않도록 설치기가 기존 서비스를 전환합니다.

화면 없는 system 서비스의 상태/로그는 `sudo systemctl status mindmate-pi.service`,
`journalctl -u mindmate-pi.service -f`로 확인합니다. 이미 키오스크를 설치한 장치를 headless로 바꾸는 경우
기존 compositor autostart의 `chromium_kiosk.sh` 항목도 제거하세요.

Git 버전 복구 시 개인 설정을 백업한 뒤 대상 커밋을 별도 checkout하여 설치합니다.
기억 DB는 Pi 설치·업데이트 대상이 아닙니다. PC 서버의 최신 mini 저장 모델은 서버 배포 설정을 따릅니다.
설치 검사만으로 실제 발화 인식률·스피커 음질·전체 대화 저장 성공을 보장하지 않으므로 장치에서 대화를 확인하세요.

2026-10-28 실제 Debian 13 aarch64/labwc 장치에서 설치·반복 업데이트·기억 서버 인증·
호출어 대기·1280×720 화면·캐릭터 전환·서비스 재시작을 확인했습니다.
배포 소스의 오프라인 테스트는 64개 중 59 통과/선택 DB 5 건너뜀입니다.
