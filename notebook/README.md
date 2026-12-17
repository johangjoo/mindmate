# 노트북 설치와 실행

이 폴더에서 PowerShell을 연다. 프로그램 세 개가 같은 Python 환경을 사용하며, 앱별 시작점과 설정은 아래와 같다.

| 목적 | 실행 | 로컬 포트 | 설정 |
|---|---|---|---|
| 시험·모델 비교 | [pc_test_app/Start-Laptop.cmd](pc_test_app/Start-Laptop.cmd) | 18768 | `.env`, `settings/assistant_profile.pc.json` |
| 일반·시연 | [MindMateProduct/Start.cmd](MindMateProduct/Start.cmd) | 18779 | [제품 설정 안내](MindMateProduct/mindmate_app/README.md) |
| 촬영·반복 시연 | [MindMateStudio/Studio.cmd](MindMateStudio/Studio.cmd) | 18780 | [촬영 설정 안내](MindMateStudio/mindmate_app/README.md) |
| 장면 분석 | [Start-Notebook-Servers.cmd](Start-Notebook-Servers.cmd) | 로컬 분석 18770 | [VLM 설치 안내](VLM-SETUP.txt) |

## 공통 환경

Windows에서 Python 3.12.10으로 준비한다. 설치 전에 각 파일이 이미 있는지 확인한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

앱별 안내에 따라 본인 서버 주소와 발급받은 키를 설정한다. 예시 주소는 연결되지 않는다. PC 서버나 GPU 모델은 음성 앱을 실행해도 자동으로 시작되지 않는다. 같은 장치를 쓰는 앱은 한 번에 하나만 실행한다.

## 시험 앱

`.env`에 직접 연결용 `OPENAI_API_KEY`와 인증된 `MINDMATE_SERVER_URL`, `MINDMATE_USER_ID`, `MINDMATE_API_KEY`를 채운다. 아래 명령에는 Node.js와 npm이 필요하다.

```powershell
if (-not (Test-Path settings/assistant_profile.pc.json)) {
    Copy-Item settings/assistant_profile.pc.example.json settings/assistant_profile.pc.json
}
Push-Location pc_test_app
npm ci
npm run build
Pop-Location
.\pc_test_app\Start-Laptop.cmd
```

진단 모드에서 Realtime 2.1과 Live 1.1, 모델별 음성을 선택할 수 있다. Live는 서버 권한이 필요하다. 자동 알림·기기 등록은 진단 모드에서 비활성화된다. 모델별 STOP과 대화 저장 조건은 [시험 앱 안내](pc_test_app/README.md)를 참고한다. 루트의 PC 시험 앱과 포트가 겹친다.

## 모델과 카메라

- 일반·촬영 앱의 한국어 호출어에는 [Zipformer 174M INT8](https://huggingface.co/kangkyu/icefall-asr-ko-streaming-zipformer-174m/tree/43f2ae25ceec9110d80b58d38419f02d618305b2)을 쓴다. 아래 첫 명령은 고정 버전의 가중치 3개와 토큰 표를 내려받아 SHA-256을 확인한다. 기존 폴더가 있으면 검사만 한다. 두 번째 명령은 오프라인 검사다.
- 시험 앱의 기존 프로필 예시는 `tools/download_korean_model.py`로 받는 모델에 맞춰져 있다. 모델마다 파일명이 다르므로 프로필과 설치 경로를 맞춘다.
- 카메라와 손바닥 STOP에는 [제스처 설치 절차](gesture/README.md)의 별도 환경과 모델이 필요하다.
- GPU 분석은 [VLM-SETUP.txt](VLM-SETUP.txt)를 따라 준비한다. 사진 세 장을 쓰는 YSI V3·V3.5 및 JHJ 판정 경로가 있다. `outputs/t079`의 일부 파일은 실행 코드다. 디렉터리를 통째로 지우면 실행할 수 없다. 워커를 종료할 때는 [Stop-Notebook-Servers.cmd](Stop-Notebook-Servers.cmd)를 쓴다.

```powershell
.\.venv\Scripts\python.exe tools\install_zipformer_174m.py
.\.venv\Scripts\python.exe tools\install_zipformer_174m.py --verify-only
```

## 저장과 전송

기억 저장을 꺼도 대화 처리에 필요한 음성·텍스트가 선택한 서비스로 전송된다. 개인 음성 등록은 녹음, 설명 기반 음성 생성은 입력한 설명을 서버로 보낸다. 카메라 분석을 사용할 때는 장면 전송 경로를 먼저 확인한다. 기기별 키·프로필·모델·로컬 대기열은 공유하지 않는다.
