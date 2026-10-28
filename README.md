# MindMate

PC·Raspberry Pi 음성 대화 클라이언트와 PostgreSQL 기반 장기기억 서버입니다.
현재 코드에는 Realtime 음성 출력과 CosyVoice 외부 음성 출력 두 경로가 있습니다.
사용자 선호 음성 및 기억 기반 선제 대화는 앞으로 검증할 연구 방향이며, 전체 기능이 완성된 상태는 아닙니다.

## 구성

```text
src/                         음성 클라이언트, 기억 조회, TTS 연결
server/                      FastAPI 기억 API, PostgreSQL + pgvector
raspberry_pi/                Pi 배포 및 터치 디스플레이
tts_experiments/cosyvoice3/  CosyVoice 서버·설치·단일 합성 (경로 호환성 유지)
settings/                   PC/Pi 실행 프로필
tools/                      실행·환경 점검·모델 다운로드
tests/                      모델/외부 API 없이 실행하는 음성 연동 테스트
eval/                       기억 비교 평가 코드 (실행 시 API 비용 발생 가능)
docs/                       기억 / 목소리 / 전체발표 문서와 현재 운영 안내
```

개인 음성 학습·비교 UI는 별도 공개 [mindmate-lab](https://github.com/johangjoo/mindmate-lab)에서 관리합니다. 연구·발표 자료는 `docs`의 세 주제 폴더에 모았으며, 기존 Word/PDF 등은 로컬 보관합니다.
모델, 녹음, 데이터셋, 생성 결과, `.env`는 어느 Git 저장소에도 포함하지 않습니다.

## PC 실행

Python 3.12.10과 Docker Desktop을 준비합니다. PowerShell에서:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

`.env`에 API 키와 서버에 등록된 `MINDMATE_USER_ID`, `MINDMATE_API_KEY`를 설정합니다.
기존 `.env`가 있다면 덮어쓰지 않습니다. 웨이크워드 모델은 `python tools/download_korean_model.py`로 준비합니다.
마이크·스피커는 `settings/assistant_profile.pc.json`과 `tools/list_audio_devices.py`로 확인합니다.

```powershell
.\start_mindmate.cmd
# 서버가 준비되면 별도 터미널에서 음성 클라이언트 실행
.venv\Scripts\python.exe src/main.py
# 서버 종료
.\stop_mindmate.cmd
```

`start_mindmate.cmd`는 서버를 실행합니다. 음성 클라이언트는 별도로 실행해야 합니다.
기본 기억 서버는 포트 8000입니다. `tools/run_memory_server_local.ps1`은 별도 개발용 포트 8001을 사용합니다.
`.env`의 `MINDMATE_SERVER_URL`이 원격 주소면 클라이언트는 그 원격 서버에 연결합니다.

## 음성 출력 선택

PC에서 두 모드를 번갈아 비교하려면 `compare_voice.cmd`를 실행하고 `1`(Realtime 음성) 또는
`2`(Realtime + CosyVoice)를 선택합니다. `run_realtime_voice.cmd`, `run_cosyvoice_voice.cmd`로 각각 바로 실행할 수도 있습니다.
기존 `.env`의 기억 서버·사용자·키·캐릭터를 유지하며, 출력 모드와 PC 프로필은 실행한 프로세스에만 적용됩니다.
DB 인증 확인 실패 시 비교 실행을 중단합니다. 대화 중 `/exit`를 입력하면 저장 후 메뉴로 돌아갑니다.
호출어는 기존처럼 `진석아`입니다. 앱 화면은 `http://127.0.0.1:8766/`에서 볼 수 있습니다.

CosyVoice 모드는 준비된 서버를 재사용하고, PC 로컬 서버가 꺼져 있으면 기존 WSL 실행 스크립트로 시작합니다.
합성 서버는 비교 메뉴를 닫아도 계속 실행됩니다. 화면 미리보기(`tools/preview_kiosk.py`)는 비교 전에 종료합니다.
읽기 전용 준비 확인: `.venv\Scripts\python.exe tools/compare_voice.py --check`.
로컬 TTS도 준비하려면 `--prepare-tts`를 함께 지정합니다.

두 실행은 현재 제품 경로를 비교합니다. CosyVoice 전용 발화 지시문과 텍스트 정리는 기존대로 적용되고,
실제 대화는 같은 DB에 저장되므로 완전히 동일한 프롬프트·기억을 고정한 벤치마크는 아닙니다.

- `MINDMATE_OUTPUT_MODE=realtime_audio`: Realtime 응답 음성 사용.
- `MINDMATE_OUTPUT_MODE=cosyvoice_tts`: Realtime 응답 텍스트를 CosyVoice 서버로 전달.
- `MINDMATE_TTS_SERVER_URL=http://127.0.0.1:8765`: PC 로컬 TTS 기본 주소.

CosyVoice는 WSL2/Linux GPU 환경에서 별도로 설치합니다. [설치와 참조 음성 설정](tts_experiments/cosyvoice3/README.md)을 먼저 완료해야 합니다.
다른 PC/Pi에서 접속하려면 해당 서버 IP와 수신 설정이 필요합니다. `127.0.0.1`은 접속하는 장치 자신입니다.

## 문서와 확인

Raspberry Pi 신규 설치는 `JHJ`를 받은 뒤 `bash raspberry_pi/setup.sh`로 진행합니다.
기존 장치는 `bash raspberry_pi/update.sh`로 소스·의존성·자동실행을 함께 갱신합니다.
키와 장치별 `settings/assistant_profile.pi.local.json`은 보존합니다. 자세한 명령은 [Pi 설치 안내](raspberry_pi/README.md)를 따릅니다.

- [기억 시스템 구조와 작업 인계 — 새 세션 시작점](docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md)
- [문서 목차 — 기억 / 목소리 / 전체발표](docs/README.md)
- [서버 주소·엔드포인트와 저장소 안내](docs/전체발표/2026-09-21_프로젝트운영_서버와저장소안내.md)
- [기억 서버 상세](server/README.md)
- [Raspberry Pi 설치](raspberry_pi/README.md)
- [디스플레이](raspberry_pi/kiosk/README.md): 로컬 HTTP/WebSocket으로 음성 상태·터치 캐릭터 전환을 연결합니다. Pi 실기기 검증은 남아 있습니다.
- [현재 상태와 다음 작업](HANDOFF.md)

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

테스트는 대화 모드·HTTP 음성 스트림·텍스트 처리·화자 프로필과 화면 통신·캐릭터 전환·서비스 입력 처리를 검사합니다.
실제 GPU 합성, 마이크, Pi 하드웨어 동작까지 보증하는 검사는 아닙니다.
