# V3.5 설치와 운영

아래 명령은 내려받은 `v3.5` 폴더 안에서 실행합니다. `run.py` 옆의 소스, JSON 설정, 웹 정적 파일과 `prompt.txt`를 함께 복사하세요. Python 가상환경은 호스트마다 새로 만듭니다.

## 1. GPU PC에서 브라우저로 시작

Windows x64 · Python 3.12 · NVIDIA RTX 5060 Laptop 8 GB에서 Qwen3-VL-4B-Instruct NF4 모델을 실행했습니다. 다음은 같은 CUDA 12.8용 PyTorch 조합을 설치하는 PowerShell 예시입니다. 먼저 `nvidia-smi`로 GPU와 드라이버를 확인하세요. CPU 전용 PyTorch에서는 이 워커가 시작되지 않습니다. [PyTorch 2.8.0 설치 조합](https://pytorch.org/get-started/previous-versions/#v280)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu128
.\.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt
.\.venv\Scripts\python.exe -m pip check
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

x86-64 Linux의 같은 CUDA 조합은 `python3 -m venv .venv`로 만든 뒤 위 설치 명령의 Python을 `.venv/bin/python`으로 바꾸세요. 단독 GPU 서버는 모니터·카메라 없이 실행할 수 있습니다.

**가중치 준비.** 기준 revision은 `ebb281ec70b05090aa6165b016eac8ec08e71b17`입니다. 같은 모델을 이미 보유했다면 `.env`의 `MINDMATE_VLM_MODEL_PATH`에 그 디렉터리를 지정하세요. 예제 상대경로 `models/Qwen3-VL-4B-Instruct`는 `v3.5/`를 기준으로 합니다. 새로 받으려면 설치한 GPU Python에서 다음 명령을 한 번 실행하세요. 체크포인트만 약 8.9 GB이고 다운로드 캐시와 Python 패키지에도 여유 공간이 필요합니다. [공식 모델 파일](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17)

```powershell
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen3-VL-4B-Instruct', revision='ebb281ec70b05090aa6165b016eac8ec08e71b17', local_dir='models/Qwen3-VL-4B-Instruct')"
.\.venv\Scripts\python.exe run.py check web
.\.venv\Scripts\python.exe run.py web
```

모델 폴더 안에 `config.json`, 토크나이저·processor 파일, 채팅 템플릿, `model.safetensors.index.json`, 두 가중치 shard가 함께 있어야 합니다. 추론 워커는 로컬 파일을 읽고 첫 관측 때 모델을 로드합니다. `web`과 `server`는 실행에 사용한 Python을 기본 워커로 선택합니다. 별도 환경을 운영할 때만 `--python GPU_PYTHON_절대경로`를 지정하세요.

브라우저에서 [로컬 웹 화면](http://127.0.0.1:8766/)을 열어 상단 `V3.5`를 확인합니다. 카메라 시작을 누르고 사용을 허용하면 약 10초 간격 구간의 세 프레임으로 첫 관측을 합니다. 같은 화면의 모의 테스트에서는 점수와 강도별 판정을 먼저 확인할 수 있습니다. 웹은 loopback에 바인딩되며 음성이나 Task 인증이 필요하지 않습니다.

## 2. 원격 기기와 연결할 GPU 서버

서버·기기·원격 GUI에 필요한 환경변수는 각 호스트에 따로 둡니다. 런처는 `run.py` 옆 `.env`를 읽으며 이미 설정된 프로세스 환경변수가 우선합니다. 예제의 주소는 실제 호스트 주소로 바꾸세요.

| 실행 역할 | `.env`에 준비할 값 |
|---|---|
| 로컬 웹 | `MINDMATE_VLM_MODEL_PATH` |
| GPU 추론 서버 | 모델 경로, `MINDMATE_VLM_SERVER_TOKEN` |
| 원격 GUI | `MINDMATE_VLM_SERVER_URL`, 같은 `MINDMATE_VLM_SERVER_TOKEN` |
| 기기 | 원격 GUI의 두 값, `MINDMATE_SERVER_URL`, `MINDMATE_USER_ID`, `MINDMATE_API_KEY`, `OPENAI_API_KEY` |

공유 토큰은 `python -c "import secrets; print(secrets.token_urlsafe(32))"`로 한 번 생성해 해당 호스트의 `.env`에 넣습니다. 서버는 공백 없는 24자 이상을 요구합니다. `MINDMATE_VLM_SERVER_URL`은 예를 들어 `http://192.0.2.10:8765` 형식이며 경로와 인증 정보는 붙이지 않습니다. 한 PC에서 웹 테스트와 전용 서버를 시험할 때는 먼저 사용하던 GPU 워커를 종료해 VRAM을 확보하세요.

```powershell
.\.venv\Scripts\python.exe run.py check server
.\.venv\Scripts\python.exe run.py server --host 0.0.0.0 --port 8765
```

방화벽에서 기기와 GUI의 접속만 허용하세요. 기본 전송은 HTTP이므로 신뢰할 수 있는 LAN에서 운영하거나 VPN·TLS를 사용합니다. 기기·GUI의 `.env`를 작성한 후 해당 폴더에서 아래 명령을 실행하세요. 실제 클라이언트가 토큰으로 `/v1/status`를 조회해 프로토콜과 정책이 일치하는지 검사합니다. 성공하면 `1 score_v3_5`가 출력되며, 모델은 첫 영상 요청 때 로드합니다.

```bash
python -c "import config, os; from proactive_v2.remote_intent import RemoteVisualIntentProcess; c=RemoteVisualIntentProcess(os.environ['MINDMATE_VLM_SERVER_URL'], os.environ['MINDMATE_VLM_SERVER_TOKEN'], decision_policy='score_v3_5'); c.start(); print(c.metadata['protocol'], c.metadata['decision_policy']); c.close()"
```

## 3. 기기에서 일정을 음성으로 알리기

기기 한 대에서는 카메라·마이크·스피커와 일정 전달을 맡는 프로세스를 하나만 실행하세요. 기존 MindMate 음성 호스트나 V2/V3 알림 서비스가 가동 중이라면 서비스 이름과 재시작 방법을 기록하고, 자동 재시작을 해제한 뒤 종료하세요. 카메라를 점유한 GUI도 닫습니다. V3.5의 `device`가 장치와 자체 Realtime 세션을 직접 엽니다. 기존 음성 호스트를 계속 사용해야 하는 제품 구성에서는 센서 입력과 출력 승인을 그 호스트에 연결하는 통합 작업이 필요합니다. 두 독립 서비스를 동시에 시작하면 같은 일정을 두 번 말하거나 장치를 열지 못할 수 있습니다.

Raspberry Pi OS 64비트(aarch64), Python 3.11을 설치 예시로 사용합니다. OpenCV로 열 수 있는 카메라와 PortAudio가 지원하는 마이크·스피커를 연결합니다. CSI 카메라는 OS가 V4L2 장치로 노출하는 구성인지 확인하세요. 서비스 계정에 카메라·오디오 장치 사용 권한과 `proactive_v1/runtime/` 쓰기 권한이 필요합니다.

```bash
sudo apt-get update
sudo apt-get install python3-venv libportaudio2
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-device.txt
python -m pip check
python -m proactive_v1.setup_models
test -e .env || (umask 077 && cp .env.example .env)
python -m sounddevice
```

`setup_models`는 [배포 manifest](proactive_v1/model_manifest.json)의 파일을 `proactive_v1/runtime/models/`에 저장하고 각 크기와 SHA-256을 대조합니다. 카메라의 CPU 사람 검출에는 `mobilenet.prototxt`와 `mobilenet.caffemodel`을 사용합니다. 빈 배포 디렉터리에 manifest 파일들을 새로 내려받고, 같은 명령을 다시 실행해 기존 파일의 해시를 확인하는 과정까지 시험했습니다.

기기의 `.env`에 실제 Task 서버의 **기본 URL**, 등록한 **사용자 ID**와 **그 사용자의 API 키**를 입력합니다. 기기는 조회할 때마다 같은 `X-API-Key`로 다음 두 요청을 순서대로 보냅니다.

1. `GET /users/{user_id}`는 비어 있지 않은 `user_id`가 담긴 사용자 프로필 JSON 객체를 반환해야 합니다. 기기는 이 ID로 일정 목록을 요청합니다.
2. `GET /users/{user_id}/future-tasks?ready_only=false&limit=500`은 일정 객체의 JSON 배열을 반환해야 합니다. 기기는 각 행의 `user_id`가 설정한 사용자와 일치하고 `status=pending`, `timezone=Asia/Seoul`인 일정 중 전달 시각이 된 항목을 처리합니다.

녹음·음성 출력을 담당하는 OpenAI Realtime에는 해당 계정 키가 필요합니다. 기본 모델은 `gpt-realtime-mini`이고, 계정이 사용할 모델은 `OPENAI_REALTIME_MODEL`에서 변경할 수 있습니다. Pi에서 Task 서버 및 `api.openai.com`의 HTTPS/WSS 연결과 시스템 시각을 확인하세요.

기기 가상환경에서 아래 명령으로 인증과 조회를 확인하세요. 행 수만 출력하며, 0건은 조회가 성공했고 목록이 비었다는 뜻입니다. 500건에 도달하면 기기는 목록이 잘렸을 가능성을 고려해 모든 일정 알림을 보류하고 아래 점검도 실패합니다. 이 경우 서버가 반환하는 해당 사용자의 일정 수와 상태를 확인하세요.

```bash
python -c "import config, sys; from db.remote_memory_helper import list_future_tasks; n=len(list_future_tasks(config.DEFAULT_USER_ID, ready_only=False, limit=500)); print('rows =', n); sys.exit('Incomplete task list: 500-row limit reached' if n >= 500 else 0)"
```

**장치 번호와 재실 센서.** 기본 카메라는 0번, 마이크·스피커는 OS 기본 장치입니다. `python -m sounddevice`로 번호를 확인하고 [장치 설정](proactive_v1/laptop_settings.json)을 복사해 `camera_index`, `microphone_index`, `speaker_index`를 바꿉니다. 기본 PIR 감지는 꺼져 있습니다. 사용할 경우 [운영 설정](proactive_v2/operations_settings.json)을 복사한 뒤 `presence.enabled=true`와 소스를 지정합니다.

| 용도 | 설정 |
|---|---|
| 외부 PIR 수집기가 상태 파일을 갱신 | `source="file"`, `path`에 0 또는 1을 담은 파일의 절대경로 |
| GPIOZero로 직접 읽기 | `source="gpiozero"`, `pin`에 배선과 일치하는 BCM 핀 번호. 가상환경에서 `from gpiozero import MotionSensor`가 성공하고 OS GPIO 백엔드 및 핀 접근 권한이 있어야 합니다. |

Pi OS 제공 GPIO 드라이버를 쓸 경우 `python3-gpiozero`와 해당 보드의 GPIO 백엔드를 OS에서 설치하고, 기기 가상환경을 처음 만들 때 `python3 -m venv --system-site-packages .venv`를 사용하면 시스템 패키지가 보입니다. PIR 활성 시 감지 대기에서 시작하며 기본 유지 시간은 600초입니다. 정해 둔 핀과 센서 출력을 실제 장치에서 확인하세요.

기존 음성 호스트와 카메라 GUI가 장치를 해제한 뒤, 아래 명령으로 설정 파일을 준비하고 입력 장치를 점검하세요.

```bash
cp -n proactive_v1/laptop_settings.json devices.local.json
cp -n proactive_v2/operations_settings.json operations.local.json
# 필요한 값을 .env 및 방금 복사한 JSON에서 수정한 뒤 실행
python run.py check device
python -c "from dataclasses import replace; from proactive_v1.laptop import LaptopSettings, check_devices; print(check_devices(replace(LaptopSettings.from_json('devices.local.json'), semantic_models=False)))"
```

마지막 명령은 약 3초 동안 카메라와 마이크에서 실제 입력을 읽습니다. `passed`가 `True`이고 `camera_frames`, `microphone_blocks`가 모두 1 이상인지 확인하세요. 실패하면 장치 번호·권한을 확인하고 다시 점검합니다. 스피커는 아래 테스트 일정의 실제 음성으로 확인하세요.

```bash
python run.py device --devices devices.local.json --operations operations.local.json --proactive-level medium
```

Task가 준비되어야 기기에서 추론을 요청합니다. 최초 인수 시험은 지정한 사용자에게 전달 가능한 **테스트 일정 하나**를 만들고, 혼자 있는 여가 장면에서 음성이 한 번만 나오는지 확인하세요. 이어서 집중 작업, 사용자 발화, 방해금지, GPU 연결 해제와 재연결, 기기 재시작 시 각각 보류·복구·중복 방지가 예상대로 동작하는지 확인합니다. 실제 발화에는 원격 음성 API 사용료가 발생할 수 있습니다. TV 소리가 Realtime VAD에 사람 발화로 잡히면 장면상 후보여도 재생은 보류됩니다.

## 4. 선택형 데스크톱 GUI

원격 GPU 서버와 연결할 PC에서 Tk가 포함된 Python을 사용합니다. Windows 공식 Python은 설치 시 Tcl/Tk 지원을 선택하고, Debian 계열 데스크톱은 `python3-tk`를 설치하세요. 새 가상환경에서 다음 명령을 실행합니다.

```bash
python -m pip install -r requirements-gui.txt
python -m tkinter
python run.py check gui
python run.py gui
```

Tk 시험 창을 닫고 다음 명령으로 진행합니다. GUI 카메라가 0번이 아니면 `MINDMATE_CAMERA_INDEX`를 설정하세요. GUI는 실제 음성 재생 없이 로컬 카메라 영상의 원격 판정과 강도 기준을 보여줍니다.

## 5. 재시작, 장애 확인과 이력 이전

기기를 먼저 전경에서 시험한 뒤 Linux에서 자동 시작하려면, 예를 들어 사용자 서비스 `~/.config/systemd/user/mindmate-v35.service`에 아래 내용을 저장하세요. 예시는 같은 사용자의 `~/mindmate/v3.5`에서 동작하며, 실제 설치 위치에 맞게 두 경로를 바꿉니다. 위의 로컬 장치 설정 파일 두 개도 있어야 합니다.

```ini
[Unit]
Description=MindMate V3.5 device

[Service]
WorkingDirectory=%h/mindmate/v3.5
ExecStart=%h/mindmate/v3.5/.venv/bin/python run.py device --devices devices.local.json --operations operations.local.json
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now mindmate-v35.service
systemctl --user status mindmate-v35.service
journalctl --user -u mindmate-v35.service -n 50
```

로그인 전 자동 시작이 필요한 호스트는 관리자가 해당 계정에 linger를 활성화한 뒤(`loginctl enable-linger 사용자계정`) 재부팅 후 오디오 장치 접근도 시험하세요. 설정을 고친 뒤 `systemctl --user restart mindmate-v35.service`로 반영합니다. 전경 실행은 Ctrl+C로 종료합니다.

| 증상 | 확인할 사항 |
|---|---|
| 서버에 연결되지 않거나 401 | GPU PC의 LAN 바인딩, 주소와 포트, 양쪽 토큰, 방화벽을 확인하고 `/v1/status`를 조회합니다. 정책명이 `score_v3_5`여야 합니다. |
| 서버는 응답하지만 첫 관측이 실패 | 기기의 원격 요청 제한은 기본 15초입니다. 첫 모델 로딩이 길면 기기가 타임아웃되고 서버는 로딩을 계속합니다. 기기는 최대 30초 간격으로 재접속하고 전달할 일정이 있으면 새 관측으로 다시 판단합니다. 로딩 후에도 반복되면 CUDA, 모델 경로, 여유 VRAM, 네트워크 지연과 GPU PC의 `proactive_v1/runtime/visual-intent/worker.log`를 확인하세요. |
| 모델 응답 후에도 관측 만료로 보류 | 기본 유효기간은 마지막 프레임 촬영 시각부터 20초입니다. 네트워크·추론·음성 준비 중 이 시간을 넘기면 재생 직전 검사에서 보류합니다. 촬영·판정·재생 시각을 기기 로그에서 비교하세요. |
| 장면상 후보인데 음성이 없음 | 기기 시계와 전달 시각, Task 조회 인증, 재실·발화·방해금지·쿨다운, Realtime 연결, 스피커 설정을 확인합니다. [판정 및 유효시간 설정](proactive_v2/visual_intent_settings.json)과 `proactive_v1/runtime/visual-intent-live/<실행>/events.jsonl`에서 보류 사유를 확인할 수 있습니다. |
| 기기 교체·업데이트 후 이미 전달한 알림이 다시 나옴 | 동일 `MINDMATE_USER_ID`의 이전 SQLite 전달 이력을 새 기기에 옮겼는지 확인합니다. |

**전달 이력 이전.** 기존 기기와 새 기기의 서비스를 모두 종료합니다. 기존 배포의 `proactive_v1/runtime/rule-v1-<사용자 해시>.sqlite3`를 새 배포의 동일 상대경로로 백업·복원하세요. 파일 이름의 해시는 사용자 ID의 SHA-256 앞 12자리입니다. 새 설치의 기존 DB는 덮어쓰기 전 별도 보관하고, 열려 있는 DB의 일부분만 복사하지 마세요. 서비스가 정상 종료되었는지 확인하고 WAL·SHM·저널 파일이 남아 있으면 SQLite 백업 기능으로 일관된 사본을 만드세요. 이 DB에 사용자별 전달 내역, 강도와 알림 설정이 있습니다. 복원된 파일에 서비스 계정이 쓸 수 있는지 확인한 뒤 새 기기 한 대만 시작하세요. GUI 관측 평가 이력은 별도이며 `%LOCALAPPDATA%/MindMate/proactive_v3_5/history.sqlite3` 또는 Linux의 `$XDG_STATE_HOME/MindMate/proactive_v3_5/history.sqlite3`(기본 `~/.local/state`)에 있습니다.

**이전 서비스로 롤백할 때**

1. V3.5 기기 서비스를 `systemctl --user disable --now mindmate-v35.service`로 중지합니다. 전경으로 실행했다면 Ctrl+C로 종료하고, 이전 서비스도 정지 상태인지 확인하세요.
2. V3.5 운영 중 새로 전달한 일정도 보존하도록 두 배포의 사용자별 SQLite DB를 각각 백업합니다. 같은 전달 이력 형식을 사용하는 V2/V3으로 돌아갈 때는 위 이전 절차에 따라 **마지막으로 가동한 V3.5의 DB**를 이전 배포의 동일 사용자 경로에 복원합니다. 별도 형식의 호스트로 돌아갈 때는 V3.5의 전달 기록을 대조하고 중복될 일정을 처리한 뒤 알림을 재개하세요.
3. GPU 서버도 전환했다면 V3.5 서버를 종료하고 이전 정책의 서버를 시작합니다. 이전 기기 설정의 GPU 주소·토큰·정책을 확인한 뒤, 교체 전에 기록한 명령으로 이전 기기 서비스 한 개만 시작하고 자동 시작 설정을 복구하세요. 기존 전달 건이 반복되지 않고 다음 테스트 일정이 한 번만 재생되는지 확인합니다.

## 검증 범위

저장소 밖에 배포 폴더만 추출한 뒤 Windows x64의 새 Python 3.12 GPU 가상환경에서 이 문서의 CUDA 패키지와 GPU 명세를 설치했습니다. `pip check`, `run.py check server`, 웹 화면·설정·모의 판정, HTTP 인증을 거치는 실제 Qwen 워커 추론을 확인했습니다. 게임·TV·휴대폰 공개 사진은 각각 `CASUAL 0.80`, 타이핑 사진은 `FOCUSED 0.70`이었습니다. 사진 한 장을 3개 시점에 반복한 시험에서 RTX 5060 Laptop의 첫 요청은 약 36초(모델 로딩 포함), 이후 세 요청은 약 4~6초가 걸렸습니다.

배포본의 `python -m unittest discover -s tests -v`는 외부 계정이나 장치 없이 실행됩니다. 별도 Python 프로세스의 실행 경로, 누락 설정, 워커가 읽은 프롬프트와 점수, 게임 중 알림 요청·집중 중 보류·재생 직전 재검사·SQLite 재개방 후 중복 방지를 점검합니다.

[실제 Qwen으로 비교한 공개 사진 5장의 결과](README.md#공개-사진으로-비교한-결과)는 같은 정지 사진을 세 시점에 반복한 평가입니다. Windows x64의 빈 Python 3.12 가상환경에 기기·GUI 의존성을 설치하고 `pip check`와 NumPy·OpenCV·sounddevice·websocket-client·Tcl/Tk 모듈 로딩을 확인했습니다. Linux aarch64용 기기 의존성은 Python 3.11 휠을 대상으로 `pip install --dry-run`으로 확인했습니다. Raspberry Pi 실기기에서 장치 드라이버·GPIO·LAN 지연·유료 음성 출력·재부팅 후 무인 실행은 배치 환경에서 확인해야 합니다.
