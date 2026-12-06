# V3.5 여가 중 음성 알림

V3.5는 시간순으로 촬영한 이미지 세 장을 보고 짧은 음성 알림을 전달하기 좋은 시점인지 판단합니다. 게임, 오락 목적의 TV 시청, 가벼운 휴대폰 사용은 몰입해서 즐기는 동안에도 `CASUAL`로 분류하도록 요청합니다. 강의를 보며 필기하는 등 업무·학습을 이어가는 모습은 `FOCUSED`, 얼굴이나 기기만 보여 활동을 식별하기 어려운 장면은 `UNKNOWN`으로 분류합니다.

촬영 시각과 이미지 세 장은 `user` 메시지로 전달됩니다. `system` 메시지에는 영어 지시문과 한국어 질문이 들어갑니다. [모델에 전달되는 프롬프트 원문](prompt.txt) · [한국어 번역 전문](prompt.ko.md)

## 독립 폴더로 실행

`v3.5/` 전체를 실행할 PC나 기기에 복사하고 그 폴더에서 시작하세요. `run.py`와 같은 위치에 프롬프트, 웹 화면, 기기 서비스와 GPU 워커의 소스가 들어 있습니다. 새 호스트에는 역할에 맞는 Python 환경이 필요하고, GPU PC에는 Qwen 가중치도 준비해야 합니다. [설치·설정·장애 복구 안내](DEPLOYMENT.md) · [환경변수 예제](.env.example)

인계받은 ZIP은 압축을 풀고 `v3.5`로 들어가세요. GitHub에서 직접 받을 때는 아래 명령으로 `YSI` 브랜치의 배포 폴더를 선택할 수 있습니다.

```bash
git clone --branch YSI --single-branch --depth 1 --filter=blob:none --sparse https://github.com/johangjoo/mindmate.git
cd mindmate
git sparse-checkout set v3.5
cd v3.5
```

| 어디서 무엇을 실행하나요? | 설치 명세 | 실행 명령 |
|---|---|---|
| GPU PC 브라우저에서 카메라로 판정 비교 | `requirements-gpu.txt` | `python run.py web` |
| 기기·GUI의 요청을 받는 GPU PC | `requirements-gpu.txt` | `python run.py server --host 0.0.0.0 --port 8765` |
| 카메라·마이크·스피커로 실제 일정 알림을 재생하는 기기 | `requirements-device.txt` | `python run.py device --proactive-level medium` |
| 원격 추론 결과를 보는 선택형 데스크톱 GUI | `requirements-gui.txt` | `python run.py gui` |

### GPU 서버 설치와 실행

다음은 Windows x64와 NVIDIA GPU, Python 3.12 기준입니다. 첫 설치에서 `.env.example`을 `.env`로 복사하고 `MINDMATE_VLM_MODEL_PATH`와 기기와 공유할 `MINDMATE_VLM_SERVER_TOKEN`을 입력하세요. Qwen 가중치 다운로드 명령과 Linux용 경로는 [GPU 설치 절차](DEPLOYMENT.md#1-gpu-pc에서-브라우저로-시작)에 있습니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu128
.\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
.\.venv\Scripts\python.exe run.py check server
.\.venv\Scripts\python.exe run.py server --host 0.0.0.0 --port 8765
```

### MindMate 기기 설치와 실행

아래는 Raspberry Pi OS 64비트와 Python 3.11 기준입니다. `.env`에는 GPU 서버 주소·공유 토큰, Task 서버 주소·사용자 ID·API 키, OpenAI API 키를 입력하세요. 기존 알림 서비스를 중지하고 전달 이력을 옮긴 뒤 시작하면 이미 안내한 일정의 중복을 방지할 수 있습니다. [장치 번호 설정과 인수 시험](DEPLOYMENT.md#3-기기에서-일정을-음성으로-알리기)

```bash
sudo apt-get install python3-venv libportaudio2
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-device.txt
python -m proactive_v1.setup_models
test -e .env || (umask 077 && cp .env.example .env)
# .env에 기기 값을 입력한 뒤 실행
python run.py check device
python run.py device --proactive-level medium
```

처음 실행하기 전 `python run.py check web`, `check server`, `check device`, `check gui` 중 해당 역할을 점검하세요. 실제 기기 배치에는 GPU PC와 Task 서버, OpenAI Realtime 연결이 필요합니다. 브라우저와 GUI의 카메라 테스트는 관측 전용입니다.

`check`는 현재 Python의 패키지와 역할별 로컬 설정을 확인합니다. GPU 역할에서는 CUDA 인식 여부와 체크포인트 파일도 확인합니다. 누락된 항목이 있으면 종료 코드는 1입니다. 실제 장치 권한·서버 인증·스피커 출력은 [기기 인수 절차](DEPLOYMENT.md#3-기기에서-일정을-음성으로-알리기)로 확인하세요. 기존 음성 호스트를 사용하는 기기는 V3.5 실행 전에 장치와 알림 전달을 어느 서비스가 맡을지 정해야 합니다.

이전 배포에서는 실행기가 저장소 상위 폴더의 코드를 불러왔습니다. 이번 배포는 네 역할의 코드·웹 파일·기본 설정을 모두 포함하고, 이 폴더의 `.env`와 현재 Python을 사용합니다. 저장소 최상위의 `proactive_v1/`, `proactive_v2/`, `proactive_v3/`를 추가로 받을 필요가 없습니다. 배포본 자체의 회귀 검사는 이 폴더에서 `python -m unittest discover -s tests -v`로 실행할 수 있습니다.

V3에서 바뀐 부분은 몰입한 여가를 포함하는 `score_v3_5` 프롬프트입니다. 이전과 동일한 일곱 필드와 점수 기준을 사용합니다. `CASUAL` 관측이 저·중·고 강도별 임계값(각각 0.85·0.70·0.55) 이상이면 장면상 알림 후보가 됩니다. 기기는 전달할 일정, 재실·발화·방해금지·쿨다운 등도 재생 직전에 확인합니다.

## 공개 사진으로 비교한 결과

Qwen3-VL-4B-Instruct(NF4)에 공개 사진 다섯 장을 넣어 V3와 V3.5를 비교했다. 사진마다 같은 이미지를 T−10초, T−5초, T에 반복했다. 최장변 640px, 최대 생성 160토큰, 샘플링 해제 조건에서 얻은 모델 점수와 중간 강도(0.70)의 장면 판정이다.

| 장면 | V3 | V3.5 | 사진 출처 |
|---|---|---|---|
| 게임패드로 플레이 | 0.20 · FOCUSED · 보류 | 0.80 · CASUAL · 후보 | [Shixart1985, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Enjoying_a_gaming_session_at_home_with_popcorn_and_a_controller_in_hand_during_a_cozy_evening.jpg) |
| 리모컨을 들고 TV 시청 | 0.70 · CASUAL · 후보 | 0.80 · CASUAL · 후보 | [Shixart1985, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Person_watches_TV_while_holding_a_remote_control.jpg) |
| 휴대폰 뉴스 목록 보기 | 0.30 · FOCUSED · 보류 | 0.80 · CASUAL · 후보 | [Japanexperterna.se, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Scrolling_on_phone.jpg) |
| 노트북에서 타이핑 | 0.20 · FOCUSED · 보류 | 0.70 · FOCUSED · 보류 | [Shixart1985, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Woman_sitting_in_her_workspace_and_typing_on_laptop.jpg) |
| 소파에서 휴식 | 0.70 · CASUAL · 후보 | 0.80 · CASUAL · 후보 | [Amin, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Man-relaxing.jpg) |

V3.5는 세 여가 장면과 소파 휴식에 모두 `ASK_PERMISSION`을 제안했다. 타이핑은 점수가 중간 강도 기준에 닿았어도 `FOCUSED`여서 보류됐다. 휴대폰 사진에서는 모델이 현재 행동을 `finger tapping screen steadily`라고 표현했지만 정지 사진으로 탭의 속도는 확인할 수 없다. 이 비교는 장면당 한 예시이며, 실제 영상에서의 인식률이나 음성 전달 성공률은 측정하지 않았다.
