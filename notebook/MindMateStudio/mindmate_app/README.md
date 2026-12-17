# MindMate 촬영

## 설치

Windows 64비트, Python 3.12, Edge 또는 Chrome, HTTPS로 연결할 수 있는 MindMate 서버와 계정이 필요합니다. `notebook` 폴더에서 PowerShell로 실행하세요. 두 앱은 가상환경을 공유합니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 계정 연결

두 가지 방식 중 하나를 선택하세요. 대화용 `OPENAI_API_KEY`는 앱별 파일, 현재 환경 변수, `notebook\.env` 순으로 찾습니다. `notebook\.env`에 있는 다른 계정 정보는 사용하지 않습니다.

- **앱별 연결**은 `notebook`에서 아래 명령으로 예시 파일을 한 번 복사한 뒤 해당 `.env`에 `MINDMATE_SERVER_URL`(경로 없는 HTTPS 주소), `MINDMATE_USER_ID`, `MINDMATE_API_KEY`를 같은 서버의 값으로 채우세요. 기존 파일이 있으면 복사하지 않고 편집하세요.

  ```powershell
  if (-not (Test-Path .\MindMateStudio\mindmate_app\.env)) {
      Copy-Item .\MindMateStudio\mindmate_app\.env.example .\MindMateStudio\mindmate_app\.env
  }
  ```

- **공용 연결**은 두 앱이 같은 계정을 쓸 때 선택하세요. 앱별 `mindmate_app\.env` 없이 `.\MindMateStudio\Setup.cmd`를 실행하고 서버 주소, 사용자 ID, MindMate 연결 키를 입력하세요. 검증한 연결 정보는 `%LOCALAPPDATA%\MindMate\Portable\connection.json`에 평문으로 저장됩니다. 대화 API 키는 환경 변수 또는 `notebook\.env`에 따로 둡니다.

연결 정보는 `%LOCALAPPDATA%\MindMate\Portable\connection.json`에 평문으로 저장됩니다. 대화 API 키는 환경 변수 또는 `notebook\.env`에 따로 둡니다.

연결 정보는 `MINDMATE_APP_ENV_FILE`, 앱의 `mindmate_app\.env`, `MINDMATE_APP_CONNECTION_FILE`, 공용 `connection.json` 순으로 선택합니다. 선택한 파일에 오류가 있으면 다른 계정으로 넘어가지 않습니다. 실제 설정 파일과 키는 공유하거나 Git에 추가하지 마세요.

## 실행

`notebook`에서 `.\MindMateStudio\Studio.cmd`를 실행하세요. 창은 `127.0.0.1:18780`에서 열립니다. 호출어 감지, 카메라와 자동 알림은 처음에 꺼져 있습니다. 대화를 시작하기 전에 설정에서 계정 연결, 답변 언어, 음성과 대화 저장을 확인하세요.

연결 오류가 나면 서버 주소, 키, 계정 권한과 서버의 음성 설정을 확인한 뒤 앱을 다시 여세요. 저장 중에는 대기 상태로 돌아온 뒤 창을 닫으세요.

## 선택 기능

- 호출어 감지는 `notebook`에서 `.\.venv\Scripts\python.exe tools\install_zipformer_174m.py`로 한국어 모델을 설치한 뒤 켜세요. `--verify-only`를 붙이면 다운로드 없이 `models\icefall-asr-ko-streaming-zipformer-174m`의 네 파일을 검사합니다. 호출어 확인 창에는 주변 음성이 글자로 표시됩니다.
- 손동작을 쓰려면 [카메라 환경과 손 모델](../../gesture/README.md)을 준비하세요. `notebook\outputs\gesture-venv`와 `notebook\gesture\models\hand_landmarker.task`를 사용합니다. 카메라를 동시에 쓰는 다른 앱은 닫으세요.
- 인원 감지와 자동 알림에는 `notebook\gesture\models`에 MobileNet-SSD의 `deploy.prototxt`와 `mobilenet_iter_73000.caffemodel`을 각각 `mobilenet.prototxt`와 `mobilenet.caffemodel`로 둡니다. [검증값](../gesture/scene_presence.py)과 배포처의 사용 조건을 확인하세요.
- 음성 기본값을 바꾸려면 앱의 `settings\assistant_profile.pi.example.json`을 같은 폴더의 `assistant_profile.pi.local.json`으로 복사해 편집하세요. 서버 계정의 로봇 이름과 선택한 목소리를 우선합니다.

## 저장과 전송

- 이 앱의 대화 저장은 처음에 꺼져 있습니다. 끄면 기존 기억은 계속 조회하며 새 대화는 기억으로 저장하지 않습니다. 사용 시간 기록과 대화 처리에 필요한 전송은 계속됩니다.
- 대화 시작과 호출 감지에 따른 실제 대화에는 음성 및 대화 정보가 전송되고 API 요금이 발생할 수 있습니다. 웹 검색을 사용할 때는 공개 키워드를 서버로 보냅니다.
- 카메라 미리보기와 손동작 판정은 로컬에서 처리합니다. 장면 분석 또는 자동 알림이 작동하면 0초·5초·10초에 수집한 사진 세 장을 서버로 보냅니다. 촬영 대상의 동의를 받으세요.

## 촬영과 알림 시연

- 화면 녹화는 별도 도구로 진행하세요. 카메라 영상, 자막, 장면 관찰과 일정이 녹화될 수 있습니다. `F`는 전체 화면, `H`는 조작 버튼 표시 전환, `C`는 화면 자막만 지웁니다.
- **알림 시연**에서 임시 일정과 마감 시각을 등록하면 이 창의 시계가 마감 20분 전부터 흐릅니다. 자동 알림은 꺼지며, 다시 켜면 계정의 허용 시간이 적용됩니다. **알림 시연 종료**로 실제 시각과 계정 일정으로 돌아갑니다. 시연 중에도 기존 계정 기억과 대화 저장 설정은 적용됩니다.
