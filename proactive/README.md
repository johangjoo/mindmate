# MindMate Proactive

카메라·마이크로 주변 상황을 관찰하고, 필요할 때 질문이나 안내 문장을 출력합니다.

3D 아바타는 `python run.py --avatar`로 실행합니다.
작은 디스플레이용 얼굴 화면과 좌우·밝기 설정은 [아바타 화면 안내](docs/avatar-display.md)를 참고하세요.

## 실행

**이 폴더의 `run.py`를 실행하세요.** IDE에서 이 파일을 열고 실행해도 됩니다.

```powershell
python run.py
```

어느 폴더에서 실행해도 설정·모델·로그는 `run.py` 위치를 기준으로 찾습니다.
프로젝트의 `.venv`가 있으면 자동으로 사용하고, 없으면 현재 Python을 사용합니다.
화면에서 **q / Esc**, 터미널에서 **Ctrl+C**로 종료합니다.
현재 발화는 터미널에 출력되며 TTS 음성 출력은 연결되어 있지 않습니다.

장치 번호 확인:

```powershell
python run.py --devices
```

## 파일 구조

```text
proactive/
├── run.py                  # 실행할 파일
├── app/                    # 실제 동작 코드
│   ├── live.py             # 센서 → 판단 → 화면·발화 실행 루프
│   ├── devices.py          # 카메라·마이크 입력을 관찰값으로 조립
│   ├── hardware.py         # OpenCV 카메라, sounddevice 마이크
│   ├── perception.py       # 자세·객체·음성·환경음 모델 추론
│   ├── pipeline.py         # 아래 판단 단계들을 순서대로 실행
│   ├── events.py           # 관찰값 → 사건과 활동 변화
│   ├── state.py            # 활동 시간과 최근 관찰 상태
│   ├── triggers.py         # 개입 조건 판정
│   ├── reasoning.py        # 상황 구성과 우선순위
│   ├── policy.py           # 발화 문장·대기·반복 제한
│   ├── ui.py               # 한국어 화면 표시
│   ├── models.py           # 관찰·사건·상황·행동 데이터 구조
│   ├── config.py           # JSON 설정과 프로젝트 경로 처리
│   ├── setup.py            # 공식 모델 다운로드와 SHA-256 검증
│   └── __init__.py
├── config/default.json     # 장치·모델·처리 주기·판단 기준
├── data/memory.json        # 현재 사용하는 일정·기억·선호 입력
├── docs/configuration.md   # 설정 변경 설명
├── requirements.txt        # 실행 의존성
├── models/                 # 기존 모델 가중치
└── logs/session.jsonl      # 실행 중 생성되는 관찰·판단 로그
```

`.venv`, `.cache`, `.tmp`, `__pycache__`는 실행 환경과 생성 파일입니다.
인식에 필요한 모델과 캐시는 그대로 사용합니다.

## 어디를 수정하면 되나요?

| 변경할 내용 | 파일 |
|---|---|
| 전체 실행 순서 | `app/live.py`, `app/pipeline.py` |
| 카메라·마이크와 인식 모델 | `app/hardware.py`, `app/perception.py` |
| 언제 먼저 말을 걸지 | `config/default.json`, `app/triggers.py` |
| 무슨 말을 할지, 반복 제한 | `app/policy.py` |
| 화면 표시 | `app/ui.py` |

현재 YOLO26n, MediaPipe Pose Landmarker Lite, Silero VAD, YAMNet을 사용합니다.
필수 모델 실패 시 오류를 출력하고 종료하는 기존 동작을 유지합니다.
타이핑·음악·한숨·충격음·일정·대화 중 대기와 발화 반복 제한도 그대로입니다.
반복 제한은 알림 종류별로 적용되며, 휴식 알림을 비활성화하면 해당 문장을 출력하지 않습니다.
장시간 작업과 음악 지속 기준은 기존 설정인 3초를 유지했습니다.

## 새 실행 환경 준비

현재 PC에서는 기존 `.venv`와 모델을 그대로 쓰므로 다시 설치할 필요가 없습니다.
새 Windows PC에서는 **64비트 Python 3.12**를 권장합니다. 아래 명령은 `mindmate/proactive` 폴더에서 실행하세요. 카메라·마이크 권한을 허용하고, 아바타 모드에는 Edge 또는 Chrome이 필요합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py --prepare-models
.\.venv\Scripts\python.exe run.py --devices
.\.venv\Scripts\python.exe run.py
# 아바타 모드
.\.venv\Scripts\python.exe run.py --avatar
```

별도 Python 패키지 설치(`pip install -e .`)는 필요하지 않습니다.
`--prepare-models`는 공식 배포처에서 `pose_landmarker_lite.task`, `face_landmarker.task`, `yolo26n.pt`를 받아 `models/`에 저장합니다. 모델 버전과 SHA-256을 고정하며, 카메라·마이크를 열지 않습니다. 같은 모델이 이미 있으면 다운로드하지 않고, 다른 기존 모델은 덮어쓰지 않습니다. 실패한 다운로드는 최종 파일로 남기지 않습니다. 가중치는 Git에 포함하지 않습니다.

MediaPipe 모델은 [Google 공식 예제](https://github.com/google-ai-edge/mediapipe/blob/master/mediapipe/tasks/web/vision/README.md)의 버전 1, YOLO26n은 [Ultralytics v8.4.0](https://github.com/ultralytics/assets/releases/tag/v8.4.0)을 사용합니다. YAMNet·Silero는 첫 로드 시 추가 다운로드가 필요할 수 있으므로 최초 실행에는 인터넷 연결 또는 팀에서 준비한 캐시가 필요합니다.

기본 `microphone_index`는 `null`이며 **현재 PC의 운영체제 기본 입력 장치**를 사용합니다. 특정 마이크를 쓰려면 `--devices`에서 확인한 번호를 `config/default.json`에 입력하세요. 카메라도 기본 번호 `0`이 다르면 같은 파일의 `camera_index`를 바꾸세요. 장치가 없는 PC에서는 센서 기능을 실행할 수 없습니다.

팀 공유용 `data/gaze_calibration.json`은 포함되어 있습니다. 카메라·사용자·화면 위치가 달라지면 아바타 화면의 **시선 맞추기**로 다시 보정하세요. 이 앱의 `data/memory.json`은 `mem_proactive`의 SQLite와 별개입니다.

Linux에서는 가상환경 Python 경로를 `.venv/bin/python`으로 바꾸고, PortAudio·OpenGL 시스템 라이브러리와 Chromium 계열 브라우저를 별도로 준비해야 합니다. 다른 PC 실장치와 Linux에서의 동작은 이번 자동 검증으로 보장하지 않습니다.

MediaPipe는 `opencv-contrib-python`, Ultralytics는 `opencv-python`을 요구하므로 두 배포판의 버전을 동일하게 고정했습니다. 두 패키지는 `cv2` 파일을 공유하므로 기존 환경을 재사용하거나 한쪽만 업그레이드·삭제하지 말고 새 가상환경을 사용하세요. `pip check`는 이 파일 중복을 검출하지 않습니다. 전체 의존성을 새 PC에 설치하는 과정과 실장치 동작은 별도 확인이 필요합니다.

## 검증 코드

테스트와 가상 시나리오는 상위 `mindmate/tests/proactive/`에 있습니다.
실제 실행 경로에서는 테스트·시뮬레이션을 불러오지 않습니다.
중복 PowerShell 런처와 패키지용 CLI는 제거하고 `run.py`로 통일했습니다.

실행·오류 처리·실장치 재시작 검증 결과는 [검증 보고서](docs/verification.md)에 정리했습니다.
