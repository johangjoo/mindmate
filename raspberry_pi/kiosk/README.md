# MindMate 키오스크 (라즈베리파이 화면 + 부팅 자동실행)

현재 실행 기준은 [Pi 설치 안내](../README.md)를 따른다. Pi는 계정의 Realtime 기본 음성 또는 Qwen 1.7B 개인 음성을 사용한다. 아래 T106의 서비스 inactive·다음 시작 대기는 당시 관찰이며, T118의 재시작·모델 적용 확인과 구분한다. 현재 서비스 상태는 아래 확인 명령으로 조회한다.

## 2026-12-01 T106 후속 설정

외부 TTS는 Qwen 1.7B를 유지하고 계정에서 Realtime 기본 음성을 선택할 수도 있다. 손바닥 STOP은 0.6초이며 JHJ 자동 선제발화는 계정·시간·센서·판단 조건을 따른다. 공통 기억/저장 ON·OFF/P5 상태·대기 수, 자동 알림 대기 이유, 카메라 미리보기·손/PIR 상태를 표시한다. Pi 화면의 학습·요리 및 음성 모델 선택은 제거했다.

- 대화 저장은 기본 ON이다. 자동 선제개입을 사용하는 Pi는 계정의 JHJ 빈도(자주·가끔·필요할 때만, 연속 허용 1·2·3회)를 약 30초마다 확인한다. Pi에서 바꾼 빈도도 같은 계정의 서버에 저장한다. 대화 중에는 변경을 잠그고, 서버에서 확인한 빈도와 대화 저장 여부는 `settings/pi_kiosk.local.json`에 보관한다.
- 자동 분석은 해당 계정의 앱 DB 활성화·허용 시간, 최근 600초 PIR 감지, 알릴 일정 조건을 확인한다. 관측 20초·장면 변경·5분 쿨다운과 발화 직전 설정/일정·claim 검증도 통과해야 발화한다. 조건 미충족 이유는 화면에 표시한다.
- 조건 충족 시 새 사진 0/5/10초 3장을 서버로 보내며 분석 완료 후 다음 분석까지 5초를 둔다. 수동 장면 분석도 사진을 전송한다. 결과에는 판정 이유와 접힌 관찰 원문을 표시한다.
- **미리보기 켜기**는 공유 카메라 영상을 기기 화면에 표시하는 설정이다. 끄더라도 자동 분석용 카메라는 별도로 계속 사용된다. 미리보기 자체는 로컬 표시이며 사진 파일은 저장하지 않는다.
- 시연 계정 `exhibition_demo` 전환이 승인됐다. 서버 선제개입은 활성화됐지만 허용 시간은 0개이므로 같은 계정의 앱에서 지정해야 한다. 개인 계정 시간표는 복사하지 않는다. 인증·허용 목록의 최종 적용은 `outputs/t106/`의 최신 배포 기록을 따른다.
- 실테스트는 나중에 진행한다. 서비스는 enabled/inactive로 유지하며 다음 부팅/로그인 자동실행만 준비한다. 최종 배포 해시·모의검사 결과·3개 화면 크기 검증은 `outputs/t106/`을 따른다.

라즈베리파이 터치스크린에 상태 화면을 띄우고, **부팅 시 [음성 프로세스]와
[화면 앱]을 자동으로 함께 실행**하기 위한 폴더입니다. 라즈베리파이 관련은 전부 여기에 모여 있습니다.

```
raspberry_pi/kiosk/
├── display/              화면 앱 (음성 프로그램의 HTTP/WebSocket에 연결)
├── chromium_kiosk.sh     Chromium 전체화면 실행 (autostart 가 호출, 직접 실행도 가능)
├── install_autostart.sh  부팅 자동실행 설치
├── detect_env.sh         환경 점검(읽기 전용, 아무것도 안 바꿈)
└── README.md             (이 파일)
```

## 자동실행 구조

### 인체감지 상태 점 (2026-12-01)

Pi 프로필에서 화면을 켜면 PIR 입력 표시도 기본 활성화된다. 센서 OUT의 기본 입력은 BCM GPIO27(물리13번)이며,
`pinctrl get 27`로 약0.2초마다 상태를 읽는다. Pi에서 `MINDMATE_PIR_CONFIGURE_INPUT=true`를 명시한 경우에만 시작 시 입력 준비를 시도한다. 미사용 `none` 핀만 입력/pull-down으로 설정하며, 이미 입력이면 유지하고 출력·다른 기능·알 수 없는 모드는 오류로 남긴다. 준비 실패 문구를 상태 옆에 표시한다. 이 동작의 실제 장치 실행은 아직 확인하지 않았다.
초록색 **인체 움직임 감지**는 HIGH, 회색 **인체 움직임 없음**은 LOW, 주황색은 읽기 오류다.
감지 후 HIGH 유지 시간은 센서 설정/출력에 따른다. 정지한 사람의 재실 여부를 확정하는 표시는 아니다.
이 점은 미리보기 버튼과 독립적으로 대기·대화 중 모두 갱신된다. PIR 신호만으로 발화하지 않으며 자동 선제개입의 최근 움직임 조건으로 함께 사용한다.

필요하면 `.env`의 `MINDMATE_PIR_ENABLED=false`로 끄거나 `MINDMATE_PIR_PIN`에 실제 BCM 번호를 설정하고 재시작한다.
PC 프로필은 기본 비활성화다. 연결되지 않은 센서의 LOW와 실제 무감지는 구별할 수 없으므로 실배선/움직임 확인이 필요하다.

```
전원 ON
 └─ 데스크톱 자동로그인 → 사용자 세션 시작
      ├─ mindmate-voice.service (systemd --user)  … 음성 프로세스, 오디오/재시작 자동
      └─ Chromium --kiosk (컴포지터 autostart)     … http://127.0.0.1:8766/
```

- **음성**은 화면이 필요 없지만 오디오가 사용자 세션에 묶여 있어 `systemd --user` 서비스로 실행.
- **화면**은 그래픽 세션 안에서만 떠서 컴포지터 autostart(wayfire/labwc/LXDE)에 등록.
- 둘 다 자동로그인된 사용자 세션이 트리거 → 결과적으로 "부팅 시 동시 실행".
- 음성 프로세스가 화면 HTTP/WebSocket도 제공한다. Chromium은 해당 서버가 준비될 때까지 기다린다.
- 기존 `mindmate-pi.service`가 활성화된 경우 설치 스크립트가 이를 중지·비활성화해 마이크와 포트 중복 점유를 방지한다.
- 서비스 실행에서는 키보드 입력을 요구하지 않는다. 상태·대화 저장 여부·JHJ 빈도를 화면 통신으로 연결한다.

## 사전 조건

2026-10-28 통합 설치: 프로젝트 루트에서 `bash raspberry_pi/setup.sh`를 실행하면
의존성·개인 설정·읽기 전용 연결 점검·이 자동실행 등록·음성 서비스 시작을 함께 처리합니다.
아래는 이미 준비된 설치를 수동 관리하는 절차입니다. 장치별 오디오는
`settings/assistant_profile.pi.local.json`을 편집합니다. labwc의 옛 `kiosk_display/start_kiosk.sh`
항목은 백업 후 새 키오스크로 교체하며, DSI 회전은 `.env`의 `MINDMATE_DISPLAY_OUTPUT`과
`MINDMATE_DISPLAY_TRANSFORM`으로 설정합니다.

먼저 `raspberry_pi/install.sh` 로 `.venv-pi`, `.env`, wakeword 모델이 준비돼 있어야 합니다.
Chromium 필요:

```bash
sudo apt install -y chromium-browser
```

## 설치 순서 (라즈베리파이에서)

```bash
# raspberry_pi/setup.sh를 실행한 저장소 루트에서
git pull --ff-only origin JHJ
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

장치별 설정은 `settings/assistant_profile.pi.local.json`의 `input_device` / `output_device`를 수정합니다.
값이 `"default"`이면 사용자 세션의 기본 오디오 장치를 사용합니다.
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

→ 브라우저에서 `http://localhost:8080/?demo=1` (정적 디자인 확인용)

실제 통신을 포함한 오프라인 검증은 프로젝트 루트에서 `python tools/preview_kiosk.py`를 실행하고
`http://127.0.0.1:8766/`을 연다. 실제 음성 프로그램과 동시에 실행하지 않는다.
화면 연결 상세와 검증 범위는 [display/README.md](display/README.md)를 확인한다.
