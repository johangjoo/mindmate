# MindMate 노트북 앱

노트북에서 음성 대화, 기억 저장, 사진 기반 상황 판단, 손바닥 STOP을 시험하는 독립 실행 소스다. 상위 저장소의 PC 서버·Raspberry Pi 소스와 Python 환경을 분리한다. 아래 명령은 모두 이 `notebook/` 폴더에서 실행한다.

## 설치와 첫 실행

Windows, Python **3.12.10**, Node.js와 npm이 필요하다. 서버 주소·등록된 계정·발급받은 API 키는 직접 설정한다. 서버와 계정을 만드는 기능은 이 앱에 포함하지 않는다.

```powershell
py -3.12 --version
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
Copy-Item settings/assistant_profile.pc.example.json settings/assistant_profile.pc.json
```

`notebook/.env`의 `OPENAI_API_KEY`, `MINDMATE_SERVER_URL`, `MINDMATE_USER_ID`, `MINDMATE_API_KEY`를 본인 값으로 채운다. `api.example.invalid`는 접속 가능한 서버가 아닌 예시다. `settings/assistant_profile.pc.json`에서 입출력 장치와 음성 설정을 조정한다. 기존 설정이 있으면 복사로 덮어쓰지 않는다. 실제 `.env`·설정 파일은 Git 제외 대상이다.

기본 예시의 `MINDMATE_PC_DIAGNOSTIC=true`는 수동 대화·모델 비교 화면을 열고 자동 알림과 기기 등록을 끈다. 앱은 이 폴더의 `.env`만 읽으며 상위 PC 폴더의 `.env`를 찾아 읽지 않는다. 이미 셸에 지정한 환경 변수는 `.env`보다 우선한다.

```powershell
Push-Location pc_test_app
npm ci
npm run build
Pop-Location
.\.venv\Scripts\python.exe -m pc_test_app.launch
```

빌드 후 `pc_test_app/Start.cmd`로도 실행할 수 있다. 화면 주소는 `http://127.0.0.1:18768`이다. 같은 컴퓨터에서 상위 PC 테스트 앱과 동시에 실행하면 포트가 겹치므로 한 앱씩 실행한다. 이 명령은 중앙 서버나 GPU VLM을 시작하지 않는다.

## 포함 기능과 서버 의존성

| 기능 | 현재 동작 | 별도 준비 |
|---|---|---|
| 수동 음성 대화 | Realtime 2.1 또는 Live 1.1 선택 | Realtime API 키, Live 사용 권한이 있는 MindMate 서버 |
| 모델별 음성 | Realtime 기본 10개·개인 음성, Live 기본 38개·설명으로 만든 음성·개인 음성 | 생성 음성·개인 TTS는 해당 서버 기능과 계정 권한 |
| 공통 기억·일정 | 시작 시 기억 조회, 저장 ON 대화 종료 후 원문·일정·일반 기억 상태 표시 | 호환되는 중앙 기억 API |
| 사진 분석 | JHJ 판정 또는 YSI V3 점수, 사진 3장 수집 후 1회 분석 | 카메라 환경, 연결된 VLM |
| 손바닥 STOP | 카메라를 공유해 응답 중단 | MediaPipe 환경과 손 인식 모델 |
| 로컬 VLM 제공 | 노트북 worker가 PC로 outbound WSS 연결 | GPU·모델·토큰·서버 등록 |

개인 음성 등록과 설명 기반 음성 생성은 서버에 데이터를 보낸다. Live 개인 TTS는 Live 출력의 전사를 외부 TTS로 합성하며 자체 Live 음성과 입력/중단 동작이 다르다. 저장 범위와 모델별 STOP 차이는 [앱 동작](pc_test_app/README.md)에 정리했다.

## 선택 설치

- 카메라와 손 인식: [gesture/README.md](gesture/README.md)의 별도 환경을 사용하고 `MINDMATE_GESTURE_PYTHON`·`MINDMATE_GESTURE_MODEL`을 지정한다. 음성 앱용 `.venv`와 분리할 수 있다.
- 한국어 호출어: `.venv`의 Python으로 `tools/download_korean_model.py`를 실행하면 모델을 다운로드한다. 수동 대화만 사용할 때와 구분한다.
- 로컬 GPU VLM: [VLM-SETUP.txt](VLM-SETUP.txt)를 따른다. `Start-Notebook-Servers.cmd`는 VLM과 worker를, `Stop-Notebook-Servers.cmd`는 자신이 소유한 프로세스를 관리한다. 앱 실행기와 별개다.
- T079 VLM runtime은 `outputs/t079/` 상대 경로와 `kit/manifest.json`의 바이트 SHA 검증을 사용한다. `kit/` 파일을 포맷하거나 줄바꿈을 변환하지 않는다. 모델·venv·overlay·토큰은 제공하지 않는다.

## 검증

2026-12-03 게시본: Python 전체 610개, VLM HTTP·관리자 23개, 프로파일 12개, snapshot·benchmark 27개가 통과했다. VLM 검사는 각각 별도 프로세스로 실행했다. 실제 GPU·가중치를 사용하지 않았으며 프로파일 검사에는 작은 torch CPU 연산이 포함된다.

프런트엔드 빌드와 브라우저 고유 114개 항목도 통과했다. 전체 실행에서 113개 통과 후 구형 음성 fixture를 현재 계약으로 고치고 해당 파일 3개를 재검증한 결과다. 운영DB·유료API·사용자 장치 호출은 없었다.

Python 검사는 노트북 폴더에서 별도 프로세스로 실행한다. 상위 저장소 검사와 한 Python 프로세스에 섞으면 같은 이름의 `src`·`pc_test_app` 모듈이 충돌할 수 있다.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
Push-Location pc_test_app
npm run build
npm run test:browser
Pop-Location
```

브라우저 검사는 Microsoft Edge와 loopback 모의 서버 `127.0.0.1:18769`를 사용한다. 기본 Python은 이 폴더의 `.venv`이며, 별도 검증 환경을 쓰려면 `MINDMATE_TEST_PYTHON`에 Python 실행 파일의 절대 경로를 지정한다. `MINDMATE_TEST_DIST`는 모의 서버가 제공할 별도 빌드 폴더를 지정한다.

이 검사들은 실제 음성 품질·마이크/스피커 에코·카메라·GPU 설치·실제 서버/API 연결을 증명하지 않는다. `pc_test_app/tests/hardware_scene.py`와 `tools/`의 실서비스 점검은 일반 단위 검사와 별개이며 실행 시 기기나 서버를 사용할 수 있다. 공개 소스 정리는 새 GPU 설치나 유료 API 실행의 성공을 의미하지 않는다.

PC 전용 TTS 서버의 speaker-profile 검사는 상위 `tests/test_voice_output_modes.py`에서 관리한다. 노트북 검사에는 TTS 클라이언트·출력 모드 검사를 유지하며 중앙 서버 소스를 복제하지 않는다.

앱 의존성 목록의 NumPy/Pillow 범위는 설치 허용 범위다. 공개 준비의 기존 검증 환경은 NumPy 2.4.3·Pillow 12.1.1·psutil 7.2.2이며, 모든 허용 버전의 신규 설치를 검증했다는 의미는 아니다. MediaPipe의 NumPy/Pillow 제한은 별도 `gesture/requirements.txt`를 따른다.

## 파일과 데이터

`src/`는 음성·기억 클라이언트, `pc_test_app/`는 앱과 UI, `proactive/`·`gesture/`는 상황/손 인식, `notebook_vlm/`은 VLM 실행 그룹과 worker다. 중앙 `server/`는 상위 저장소에서 관리한다.

개인 음성·대화·사진, API 키, 실제 설정, 모델, 빌드 산출물과 runtime 기록은 Git에 포함하지 않는다. 저장 실패 대화는 사용자 상태 폴더의 `MindMate/memory-outbox`, 앱의 선택·시험 기록·음성 생성 복구 정보는 로컬 출력 폴더에 남을 수 있다. 소스를 공유할 때 이 파일을 함께 복사하지 않는다.
