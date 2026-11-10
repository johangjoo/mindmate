# 설치와 환경 설정

GPU PC에서 추론하고 MindMate 기기에서 상시 실행하려면 [기기 실행 안내](../proactive_v2/DEVICE.md)를 따른다.

이 문서는 코드와 로컬 환경 조사에 근거한 설치 절차다. 이번 공개 정리에서는 패키지 설치·업데이트·가상환경 재생성·모델 다운로드를 하지 않았다. 깨끗한 컴퓨터에서 전체 설치를 검증한 배포본은 아니다. 기존 환경에서는 아래 설치 명령을 일괄 재실행하지 않는다.

## 환경을 나누는 이유

| 환경 | 기본 위치 | 목적/명세 |
|---|---|---|
| 앱 | `venv/` | 루트 콘솔·Task/Memory·LaptopVoice. `requirements.txt`, 장치에는 `proactive_v1/requirements-laptop.txt` |
| GPU worker | `experiments/activity_recognition/.venv/` | CUDA PyTorch/Transformers/NF4. `proactive_v1/requirements-vlm.txt` 및 CUDA 패키지 |

현재 앱은 일부 장치 패키지를 `proactive_v1/runtime/deps/`, GPU는 bitsandbytes 등을 `runtime/vlm-deps/`에서 우선 읽는다. 이 디렉터리들은 설치 산출물이며 Git에 포함하지 않는다. 새 환경에서는 각 venv에 명세를 설치할 수 있다. V1과 V2는 같은 앱/GPU 환경을 사용한다.

관찰된 앱 환경: Python 3.12, websocket-client 1.9.0, python-dotenv 1.1.1, NumPy 2.4.3, sounddevice 0.5.5, opencv-python-headless 4.13.0.92, pytest 9.0.3, Pillow 12.3.0. 앱 환경에는 aiohttp/tzdata가 설치되어 있지 않았다. tzdata는 Windows의 IANA 시간대 지원을 위한 설치 명세이며 이번 실제 설치 확인과 구분한다.

GPU 기록: torch 2.8.0+cu128, torchvision 0.23.0+cu128, transformers 4.57.1, accelerate 1.11.0, huggingface-hub 0.36.0, bitsandbytes 0.48.2. NVIDIA 드라이버/휠 지원은 사용 장치에 맞아야 한다. 기존 실험의 `requirements-lock.txt`는 당시 관찰된 설치 목록이며 모든 실행 환경의 공통 lock이 아니다.

## 새 checkout의 앱 환경

다음 명령은 저장소 루트의 PowerShell에서 실행하는 **신규 설치 예시**다. 기존 `venv/`가 있으면 재생성하지 않는다.

```powershell
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
# 실제 노트북 카메라·마이크·스피커 경로를 쓸 때
.\venv\Scripts\python.exe -m pip install -r proactive_v1/requirements-laptop.txt
# Calendar 기능을 쓸 때만
.\venv\Scripts\python.exe -m pip install -r requirements-calendar.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

`.env`에 OPENAI_API_KEY, 외부 Memory 서버 주소·사용자 ID·API key를 입력한다. 예제 localhost에는 서버가 자동 설치되지 않는다. `config.py`에는 기존 외부 서버 기본 주소가 남아 있으므로 자신의 서버 주소를 명시한다. 기본 콘솔도 설정에 따라 발화/세션을 외부 서버에 저장한다. 예제는 두 자동 저장 설정을 false로 두며 실제 `.env`는 변경하지 않는다.

Google Calendar는 본인의 OAuth 클라이언트 `credentials.json`과 최초 로그인 후 생성되는 `google_calendar_token.json`을 사용한다. 둘 다 Git 제외다. 키나 토큰을 README/명령 기록/테스트 fixture에 붙여넣지 않는다.

## GPU와 Qwen 모델

Visual Intent는 Qwen3-VL-4B-Instruct/NF4를 유지한다. 모델 파일은 저장소에 포함하지 않으며 필요한 공간을 별도로 확보해야 한다. 이미 다운로드한 동일 모델의 전체 디렉터리(두 safetensors shard, config/tokenizer/processor 관련 파일)를 준비한다.

신규 GPU 환경 예시이며 이번 작업에서 실행하지 않았다:

```powershell
py -3.12 -m venv experiments/activity_recognition/.venv
.\experiments\activity_recognition\.venv\Scripts\python.exe -m pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu128
.\experiments\activity_recognition\.venv\Scripts\python.exe -m pip install -r proactive_v1/requirements-vlm.txt
```

모델 출처는 [Qwen/Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct)다. 개발 기준 revision은 `ebb281ec70b05090aa6165b016eac8ec08e71b17`이며 다른 revision의 동일 결과는 보장하지 않는다. 모델을 준비할 때에는 해당 배포의 파일과 이용 조건을 확인한다. 이번 작업에서 다운로드하지 않았다.

`.env` 또는 실행 프로세스 환경에 지정한다. 모델 디렉터리 예시 자체는 생성되지 않는다.

```powershell
$env:MINDMATE_VLM_MODEL_PATH='proactive_v1/runtime/models/Qwen3-VL-4B-Instruct'
.\venv\Scripts\python.exe main.py --visual-intent
```

상대경로는 저장소 루트 기준이며 절대경로도 가능하다. 없는 디렉터리를 지정하면 실패하고 다른 모델/원격 다운로드로 자동 대체하지 않는다. 빈 값은 기존 동작을 유지한다: Visual Intent는 프로젝트 내부 고정 snapshot을 읽고, 기존 `--proactive`는 설정의 공식 model_id를 사용한다(캐시가 없으면 이 기존 경로는 다운로드를 시도할 수 있다). 환경변수는 main이 읽은 .env에서 worker에 상속되지만, worker를 직접 실행하면 셸 환경에 직접 지정해야 한다.

GPU Python 위치가 다르면 `proactive_v1/vlm_settings.json`을 Git 제외 `proactive_v1/vlm_settings.local.json`으로 복사해 `python_executable`만 수정하고 `--proactive-settings`로 전달한다. `model_id`는 기존 4B 식별자를 유지하고 실제 디렉터리는 환경변수로 지정한다. Windows Scripts 경로가 기본이므로 Linux의 bin/python을 자동으로 선택하지는 않는다.

기존 사람 존재 안전 센서에는 `proactive_v1/runtime/models/`의 MobileNet-SSD 파일이 필요하다. 출처·크기·해시는 `model_manifest.json`에 있다. 새 환경에서 `python -m proactive_v1.setup_models`로 준비할 수 있지만, 이 명령은 파일이 없으면 네트워크 다운로드를 수행한다. 이번 정리에서는 실행하지 않았다. 기존 파일이 없다고 얼굴 정면 검출로만 조용히 대체된 환경을 동일 검증 환경으로 보고하지 않는다.

## V1 서버 계약

기본 V1/V2는 JHJ 브랜치의 `future_tasks` 마이그레이션과 `/users/{user_id}/future-tasks` API가 배포된 서버가 필요하다. 클라이언트가 서버 DB를 직접 연결하거나 마이그레이션하지 않는다. `MINDMATE_SERVER_URL`, `MINDMATE_USER_ID`, `MINDMATE_API_KEY`를 설정하고 `python main.py --proactive-v1` 또는 `--proactive-v2`로 실행한다. 현재 날짜 정책은 서버 일정의 `Asia/Seoul` 기준이다. 다른 시간대의 일정은 임의 변환하지 않고 제외한다. 알림 시각·중요도 설정은 [공통 Task 알림](task-reminders.md), 상황 규칙은 [V1 가이드](proactive-v1.md)를 참고한다.
