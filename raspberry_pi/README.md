# Raspberry Pi 설치와 업데이트

## 현재 게시 소스 기준

Realtime 2.1을 사용하며 대화 시작마다 서버의 계정 음성 설정을 확인한다. 기본 음성을 선택한 계정은 Realtime 음성으로, 개인 음성을 선택한 계정은 Qwen 1.7B로 출력한다. 고정되는 것은 외부 TTS의 모델 크기다. 저장한 대화의 일정은 종료 직후 처리하고 일반 기억은 사용자별 5세션 단위로 정리한다. 손바닥 STOP 설치 기본값은 0.6초다.

T118(2026-12-02)에서 모델 전환 후 Pi 서비스 재시작과 active 상태를 확인했다. 아래 12월1일의 다음 시작 대기·inactive·VLM 상태는 당시 관찰 기록이며 현재 상태를 뜻하지 않는다. 기기별 `outputs/` 증빙은 이 게시본에 포함하지 않는다. 현재 가동 여부는 [실행 상태와 복구](#실행-상태와-복구)의 명령으로 확인한다.

## 2026-12-01 모바일 목소리 설정 (T-108)

모바일의 **목소리 설정 저장**은 PC 서버의 계정 설정을 갱신한다. 저장할 때 Pi 전원은 필요 없다. Pi는 호출어 또는 자동 알람으로 대화를 시작할 때 서버에서 설정을 한 번 읽는다. 기본 목소리를 저장하면 선택한 Realtime 음성으로 출력하고, 개인 목소리를 저장하면 Qwen 1.7B에 등록 음성을 적용한다. 선택이 없는 계정은 기존 음성 설정을 사용한다. 알람도 같은 대화의 목소리로 재생한다.

실기기에서 인증 조회·10개 목소리 목록·기존 기본값 처리를 확인했다. 설치 시점에 서비스가 실행 중이어서 배포 파일을 준비했고, T-107과 T-108은 다음 정상 서비스 시작 때 순서대로 적용된다. 실물 스피커 청취 시험은 남아 있다.

## 2026-12-01 Pi 통합 설정·후속 요청 (T-106)

Pi 외부 TTS는 **Qwen 1.7B**, 손바닥 STOP은 **0.6초**를 사용한다. JHJ 자동 선제발화는 계정 활성화·허용 시간과 센서·판단 조건을 함께 따른다. 공개 HTTPS API로 기억·음성을 연결하므로 클라이언트 SSH 터널은 필요 없다. `cosyvoice_tts`는 외부 TTS 경로의 기존 내부 설정 이름이며 이 경로의 실제 요청·응답 모델은 `qwen-1.7b`로 검사한다. 계정의 Realtime 기본 음성 선택은 별도로 적용한다. 호출어·오디오 프로필·30초 무응답 종료는 유지한다.

- 화면: 공통 기억/대화 저장 ON·OFF, P5 상태·대기 수, 계정 음성 상태, JHJ 빈도, 자동 알림 대기 이유, 카메라 미리보기·손/PIR 상태. Pi 화면의 캐릭터·음성 모델 선택은 제공하지 않는다.
- 저장 기본 ON. 저장한 대화의 원문을 업로드하고 일정 변경은 종료 직후 먼저 처리한다. 일반 기억은 같은 사용자의 5세션마다 정리하며 그 전 원문은 다음 대화에 첨부한다. 저장 OFF여도 기존 기억은 조회한다. 기억 조회 실패 시 대화 시작을 보류한다.
- JHJ 자주/가끔/필요할 때만은 연속 허용 1/2/3회이며 실제 자동 판정에 적용한다. 저장 여부와 빈도만 `settings/pi_kiosk.local.json`에 원자적으로 저장한다.
- 자동 알림은 앱 DB의 **해당 계정** 활성화·허용 시간, 최근 600초 PIR 감지, 알릴 일정, 최신 관측 20초, 장면 변경 검사, 5분 쿨다운을 모두 통과해야 한다. 발화 직전 일정·설정을 다시 확인하고 서버 claim으로 중복을 막는다. 빈도 선택이 허용 시간이나 알릴 일정을 대신하지 않는다.
- 조건 충족 시 새 사진을 0/5/10초에 3장 모아 PC 공개 API로 보내고 노트북 VLM이 JHJ로 분석한다. 분석 완료 뒤 다음 분석까지 5초를 둔다. 수동 장면 분석도 서버에 사진을 보낸다. PC API·Qwen 음성 서버와 노트북 VLM이 준비돼 있어야 한다.
- 카메라는 자동 판정·대화·미리보기가 공유한다. 미리보기는 화면에서 명시적으로 켰을 때만 기기 안에 표시하며, 미리보기를 끈다고 자동 분석용 카메라까지 꺼지는 것은 아니다. 사진 파일은 저장하지 않는다.
- STOP은 엄지를 제외한 네 손가락의 손바닥 판정·손가락 간격 무관·`MINDMATE_GESTURE_HOLD_SECONDS=0.6`이다. Pi의 PIR 입력 준비는 명시 opt-in일 때만 실행하며 미사용 `none` 핀만 입력/pull-down으로 설정한다. 이미 다른 기능으로 쓰이는 핀은 덮어쓰지 않고 화면에 오류를 표시한다.
- 시연 계정의 서버 선제개입 설정은 활성화됐지만 허용 시간은 **0개**다. 앱에서 이 계정의 시간을 지정해야 하며 기존 개인 계정 시간표는 복사하지 않는다. 서버 TTS/VLM 허용 목록 반영·API/supervisor 재시작과 공개 계정 인증은 확인했다. Realtime은 기존 Pi의 OpenAI 키를 사용하며 별도 grant는 변경하지 않았다. VLM은 현재 오프라인이며 실제 추론은 하지 않았다. Pi 인증 변경의 최종 적용 여부는 `outputs/t106/`의 최신 기록을 따른다. 키는 문서·소스에 기록하지 않는다.
- 실테스트를 나중에 하겠다는 요청에 따라 서비스는 **enabled/inactive**로 유지한다. 다음 부팅/로그인 자동실행 준비 상태이며 지금 실행·실촬영·실발화를 확인한 상태는 아니다. 최종 배포 해시·모의검사 수는 `outputs/t106/`을 따른다. 준비 후 수동 시작은 `systemctl --user start mindmate-voice.service`다.

아래 10~11월 설치 기록의 캐릭터 전환·Realtime/CosyVoice 선택·SSH 터널 안내는 이전 구성이다. 최신 Pi 동작은 문서 상단의 현재 게시 소스 기준을 우선한다. 당시 후속 변경은 노트북 앱·모델·기존 DB 기억 원문을 변경하지 않았다.

2026-11-16 T-056: 제품 연결은 `운영 서버 주소(게시본에서 생략)`의 인증된 TTS/VLM API를 사용한다. 서버 PC는 켜 두되 Pi의 SSH 터널은 필요 없다. 기존 Pi는 소스 업데이트/백업 후 `.venv-pi/bin/python tools/use_public_inference.py`로 공개 경로 health를 확인하고 URL을 전환한다. 이후 `systemctl --user restart mindmate-voice.service`. 개인 계정/오디오/목소리는 유지한다. 사용자 지정 PC 시험 우선 순서에 따라 Pi는 꺼진 상태로 이번 설치는 미실행이며, 기존 SSH주소 설정을 그대로 두면 동작하지 않는다. 새로운 설치는 기본 TTS 주소를 공개 API에서 유도한다.

`JHJ`의 최신 음성·터치 화면 클라이언트를 설치합니다. Pi는 호출어 감지, 마이크·스피커,
Realtime 연결과 화면을 실행합니다. 기억 API/PostgreSQL은 기존 PC/서버에서,
개인 음성을 선택하면 합성은 PC GPU 서버의 Qwen 1.7B에서 실행합니다.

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
- Pi에서 접속할 실제 HTTPS API 서버 URL
- 기존 서버에 등록된 사용자 ID와 사용자 API 키

기존 `.env`에 유효한 값이 있으면 그대로 유지합니다. 새 사용자 계정은 자동으로 만들지 않습니다.
비대화식 SSH 설치에서는 `.env`에 위 값을 먼저 넣어야 합니다. 키를 Git에 올리지 않습니다.
Pi의 외부 TTS 엔진은 Qwen 1.7B로 고정하며 계정에서 Realtime 기본 음성을 선택할 수도 있습니다. 기존 study 식별자는 화면 자산과 이전 클라이언트 호환에만 사용하며 캐릭터 선택은 제공하지 않습니다.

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

## 오디오·화면·음성 연결

```bash
bash raspberry_pi/list_audio_devices.sh
nano settings/assistant_profile.pi.local.json
bash raspberry_pi/check.sh --network
```

기본 입력/출력은 사용자 세션의 `default`입니다. 장치를 바꾸려면 로컬 JSON의 `input_device`,
`output_device`에 장치 이름을 넣으세요. 호출어 마이크는 16 kHz 입력을 지원해야 합니다.
`check.sh`는 장치 열거뿐 아니라 실제 스트림 설정 호환성을 검사합니다.
`--network`는 사용자 인증 GET과 선택한 TTS의 health GET만 수행하며 대화 생성·추출·DB 재구축은 하지 않습니다.

현재 Pi의 개인 음성 경로는 인증된 공개 API의 Qwen 1.7B를 사용합니다. 기본 음성을 선택한 계정은 Realtime으로 출력합니다. 아래 직접 GPU 주소·SSH 터널 절은 이전 구성 참고이며 현재 설치 설정에 적용하지 않습니다.

### 이전 직접 TTS 연결 기록

과거 CosyVoice 직접 연결 설정:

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


### 화면 연결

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

화면 주소는 Pi 안의 `http://127.0.0.1:8766/`입니다. 대기 중 대화 저장 여부와 JHJ 빈도를 변경할 수 있으며 대화 중에는 설정을 잠급니다.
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
