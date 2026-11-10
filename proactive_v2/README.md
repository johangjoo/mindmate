# Proactive V2

Proactive V2는 사용자가 무엇을 하고 있는지 카메라로 보고, 말을 걸어도 되는 순간에만 서버의 Task(할 일·일정)를
음성으로 직접 알려 주는 기능이다. 집중하고 있거나 말하는 중이면 기다리고, 같은 Task를 두 번 알리지 않는다.

- 상시 기기 실행 명령·PIR·장애 처리 세부: [DEVICE.md](DEVICE.md)
- 모델 성능과 한계: [docs/visual-intent.md](../docs/visual-intent.md), Task 정책: [docs/task-reminders.md](../docs/task-reminders.md)
- 과거 실험 API/데모 기록: [VISUAL_INTENT.md](VISUAL_INTENT.md)

## 1. 아키텍처

| 장비 | 역할 | 진입점 |
|---|---|---|
| Raspberry Pi(기기) | PIR·카메라·마이크·스피커, Task 조회, 발화 판단, 재생과 ACK, 로컬 SQLite 이력 | `python -m proactive_v2.device_runtime` |
| GPU PC | 이미지 3장으로 Qwen3-VL-4B(NF4) 집중 상태 추론만 수행. Task·음성·DB 없음 | `python -m proactive_v2.visual_intent_server` |
| 외부 Memory API | 사용자별 future-tasks 원본(이 저장소에 서버 구현 없음) | `db/remote_memory_helper.py` |
| OpenAI Realtime | 기기 전용 음성 연결: 서버 VAD, 전사, 알림 음성 생성 | `proactive_v1/laptop_voice.py` |

```mermaid
flowchart TD
    PIR[PIR 감지] --> Gate{PresenceGate}
    Gate -- IDLE --> Off[카메라·마이크 닫음, GPU 요청 없음]
    Gate -- ACTIVE / GRACE 600초 --> Sensors[카메라·마이크]
    Sensors --> Buffer[T-10/T-5/T 프레임]
    Sensors --> Voice[Realtime 서버 VAD]
    Tasks[Task 조회] --> Need{전달 가능한 Task?}
    Need -- 없음 --> Skip[GPU 요청 생략]
    Need -- 있음 --> GPU[GPU PC Qwen 추론]
    Buffer --> GPU
    GPU --> Bridge[VisualIntentBridge: ASK/WAIT, 관측 시각]
    Bridge --> Decide[Agent + Task 정책]
    Voice --> Decide
    Decide -- 허용 --> TTS[음성 생성]
    TTS --> Final[재생 직전 재검사]
    Final -- 통과 --> Play[재생]
    Play --> Ack[ACK 후 중복 방지 확정]
```

기기에는 GPU 모델 의존성(torch, transformers)이 필요 없다. 기기는 원격 GPU 주소/토큰이 없으면 로컬 CUDA를
시도하지 않고 시작 오류를 낸다. `device_runtime`의 import는 torch와 `experiments` 패키지를 불러오지 않는다(테스트로 확인).

### 두 실행 경로의 차이

| 항목 | `device_runtime` (상시 기기) | `main.py --proactive-v2` (개발 콘솔) |
|---|---|---|
| GPU 추론 | 원격 필수(`MINDMATE_VLM_SERVER_URL/TOKEN`) | 원격 변수가 있으면 원격, 없으면 로컬 GPU worker |
| 대화 상태 | `DeviceSession`: 전용 음성 연결 상태만 반영 | 본 앱 Realtime 세션의 응답 중/모드 전환 상태 반영 |
| PIR/DB 정리 | `operations_settings.json` 사용 | 사용하지 않음(항상 ACTIVE, 자동 정리 꺼짐) |
| 콘솔 명령 | 없음(SIGTERM/Ctrl+C 종료) | `/proactive ...`, `/intent ...` |

## 2. 파일과 모듈의 책임

| 파일 | 책임 |
|---|---|
| `device_runtime.py` | Raspberry Pi 상시 실행 진입점. 설정 로드, PIR/보관 설정, 원격 GPU 필수 검사 |
| `visual_intent_live.py` | `VisualIntentLiveService`: 센서·음성·Task·추론·재생 gate를 묶는 V2 호스트. 발화 보류, 재생 직전 재검사, `speech_latency`/`speech_stats` 기록 |
| `visual_intent_bridge.py` | Qwen 결과 → Agent 예측. 관측 유효시간(20초), DND, 대화 뒤 보류, 서버 VAD 발화 보류 |
| `visual_intent.py` | 모델 프롬프트·출력 파싱(`parse_intent`), GPU 쪽 `VisualIntentEstimator` |
| `presence.py` | PIR `PresenceGate`(IDLE/ACTIVE/GRACE), `file`/`gpiozero` 센서 소스 |
| `lifecycle.py` | SQLite·실행 폴더 보관 기간 정리(7일/30일) |
| `remote_intent.py` | 기기 → GPU PC HTTP 클라이언트, 재시도, 응답 검증 |
| `intent_protocol.py` | 기기·서버 공용 요청 크기·프레임 검증 규칙 |
| `visual_intent_server.py` | GPU PC HTTP 추론 서버(토큰 인증, 한 번에 하나씩 처리) |
| `visual_intent_process.py`, `visual_intent_worker.py` | GPU worker 프로세스 관리와 Qwen 실행(`experiments/activity_recognition` backend 재사용) |
| `visual_intent_metrics.py` | 실행 기록(`events.jsonl`)의 지연·미발화 집계 도구 |
| `task_urgency.py` | 알림 가능한 Task를 예정 시각 기준 긴급도로 정렬. 내용 중요도는 순서에 반영하지 않음 |
| `visual_intent_settings.json`, `operations_settings.json` | V2 전용 설정 |
| `tests/` | V2 전용 테스트(Mock: API·카메라·마이크·GPU 없음) |

## 3. V1 공용 코드에 대한 의존성

V2는 아래 V1 모듈을 복사하지 않고 `proactive_v1`에서 그대로 import한다. 방향은 V2 → V1 한쪽뿐이며,
`proactive_v1`의 기능 모듈은 `proactive_v2`를 import하지 않는다(`tests/test_package_layout.py`가 확인).

| V1 모듈 | V2에서 쓰는 이유 |
|---|---|
| `agent`, `models`, `storage`, `output`, `runtime`, `clock`, `config` | 판단·전달 상태·SQLite·ACK 기록(V1과 같은 DB 형식) |
| `service.ProactiveService` | `VisualIntentLiveService`의 부모 클래스(장치 수명·출력 잠금) |
| `task_notifications`, `future_tasks`, `memory`, `companion`, `companion_dialogue` | Task 조회·알림 정책·중복 방지, 직접 발화와 후속 대화 |
| `laptop`, `laptop_voice`, `laptop_sensors`, `frame_quality`, `vlm_frames` | 카메라·마이크·스피커와 Realtime 음성 계층(이름은 노트북 실험에서 시작했지만 기기 공용) |
| `vlm_config`, `vlm_process` | GPU worker 설정·프로세스 공통 처리 |
| `settings.json`, `laptop_settings.json` | Agent 공통 정책, 장치 번호 |

`ProactiveService` 상속 때문에 V2가 기존 허락 질문 실험 서비스에 의존한다. 분리는 큰 변경이라 이번에는 하지 않았다.

**호환 wrapper.** 연구 코드(`experiments/activity_recognition/vlm_ab`)와 이전 명령을 위해 `proactive_v1`에
`visual_intent`, `visual_intent_bridge`, `visual_intent_live`, `visual_intent_process`, `visual_intent_metrics`,
`device_runtime`, `visual_intent_server` wrapper를 남겼다. 같은 모듈 객체를 가리키므로 기존 import·patch가 그대로 동작한다.
새 코드는 `proactive_v2`를 직접 사용한다.

**실행 데이터 위치는 바꾸지 않았다.** 실행 기록·SQLite·GPU 의존성은 계속 `proactive_v1/runtime/`
(`visual-intent-live/`, `vlm-deps/` 등)에 있다. 기존 데이터를 옮기지 않기 위해서다.

## 4. 설치와 실행

모든 명령은 저장소 루트에서 실행한다.

| 환경 | 설치 |
|---|---|
| Raspberry Pi | `requirements.txt` + `proactive_v1/requirements-laptop.txt`, 시스템 `libportaudio2`. `gpiozero` PIR을 쓸 때만 `gpiozero` |
| GPU PC | 기존 `experiments/activity_recognition/.venv`(CUDA torch) + `proactive_v1/requirements-vlm.txt`, `numpy`, `opencv-python-headless` |
| 개발/테스트 PC | `requirements-dev.txt` |

```bash
# GPU PC (토큰은 24자 이상, 저장소에 기록하지 않는다)
MINDMATE_VLM_SERVER_TOKEN=... MINDMATE_VLM_MODEL_PATH=... \
  python -m proactive_v2.visual_intent_server --host 0.0.0.0 --port 8765

# Raspberry Pi (.env에 OPENAI_API_KEY, MINDMATE_SERVER_URL, MINDMATE_USER_ID, MINDMATE_API_KEY)
MINDMATE_VLM_SERVER_URL=http://GPU_PC_LAN_IP:8765 MINDMATE_VLM_SERVER_TOKEN=... \
  python -m proactive_v2.device_runtime

# 개발 콘솔(기존 앱과 함께)
python main.py --proactive-v2
```

이전 명령 `python -m proactive_v1.device_runtime`, `python -m proactive_v1.visual_intent_server`도 wrapper로 계속 동작한다.
GPU PC는 `proactive_v2`, `proactive_v1`, `experiments/activity_recognition`을 모두 받아야 한다. 방화벽·TLS 등은 [DEVICE.md](DEVICE.md)를 따른다.

## 5. 설정

### 여러 Task의 알림 순서

시간 긴급도는 매 선택마다 계산한다: **예정 시각 지남 → 2시간 이내 → 24시간 이내 → 그 이후**.
날짜만 있는 Task는 오늘이면 보통, 미래 날짜면 낮음으로 분류하며 남은 초는 추정하지 않는다.
같은 등급이면 예정 날짜/시각, 알림 가능 시각, 후보 ID 순이다. 날짜 전용 항목은 같은 날짜의 시각 지정 항목 뒤에 둔다.
DB/로컬 `priority`는 보존하지만 현재 V2 순서에는 사용하지 않는다.

알림 가능한 Task만 한 건씩 선택하고 최소 5분 간격과 중복 방지를 유지한다.
`remind_at`을 따로 지정하지 않은 시각 지정 Task는 예정 시각부터 후보가 된다. 긴급도 계산만으로 사전 알림이 생기지는 않는다.
시각이 지난 Task는 기존처럼 일정 날짜가 끝나면 만료한다.

| 파일 | 주요 값 |
|---|---|
| `proactive_v2/visual_intent_settings.json` | `observation_max_age_seconds` 20, `speech_end_hold_seconds` 3, `block_on_sound_rms` false, `conversation_hold_seconds` 15, `voice_recheck_timeout_seconds` 8, `inference_requires_task` true, `decision_policy` `focus_aware`, `dnd_start/end` |
| `proactive_v2/operations_settings.json` | `presence.hold_seconds` 600(GRACE), `presence.enabled`(기본 false: 센서 미확정), `retention` 판단·관측 7일, 오류·통계·전달 이력 30일 |
| `proactive_v1/settings.json` | Agent 공통: `output_ack_timeout_seconds`, `cooldown_seconds`(5분) 등 |
| `proactive_v1/laptop_settings.json` | `camera_index`, `microphone_index`, `speaker_index`, `vad_threshold` |
| `.env` (`.env.example` 참고) | 인증·서버 주소, `MINDMATE_VLM_SERVER_URL/TOKEN`, `MINDMATE_VLM_MODEL_PATH` |

기기별 값은 `*.local.json`(Git 제외) 사본을 만들어 `--intent-settings`, `--operations`, `--devices`로 지정한다.

### 발화를 막는 조건

판단 시점과 재생 직전에 같은 조건을 다시 확인한다. 생성한 음성은 일시적 보류(발화 중, 발화 종료 3초, 장면 재확인, 관측 만료)에서만
최대 `voice_recheck_timeout_seconds` 동안 기다리고, 나머지는 즉시 버린다.

- PIR IDLE, Task 조회 실패·완료·만료, 모델 미준비·결과 무효, 오래된 카메라 프레임
- **Realtime 서버 VAD가 사용자 음성을 듣는 중**, 발화 종료 뒤 3초, 텍스트 입력 뒤 15초, 본 앱 대화 응답 중
- VLM WAIT(FOCUSED 등), 사람 수가 1명이 아님, DND, `/proactive pause`·off, 최소 간격 5분·미응답·거절 보류

소리 크기(RMS)는 V2 직접 알림을 막지 않는다(`block_on_sound_rms` false). 서버 VAD는 사용자 본인과 TV·다른 사람 음성을
구분하지 못하고, 재생 중에는 마이크를 보내지 않으므로 끼어들기를 감지하지 못한다. 대신 재생 중 본 앱 응답·연결 해제가
생기면 재생을 멈추고 `UNKNOWN`으로 남겨 자동 재전송하지 않는다.

### 관측 유효시간

`observation_max_age_seconds`는 20초(코드 기본값 10초, 60초 이하만 허용)다. 추론 4.5~6초 뒤 Task 조회와 음성 생성이
이어지면 10초로는 재생 직전에 만료되는 일이 있었다. 새 결과(WAIT 포함)가 오면 항상 교체되고 장면 변화는 즉시 무효화하므로
20초는 새 결과가 없는 동안에만 적용된다. 실제 기기에서 `speech_latency`의 `capture_to_audio_s`로 다시 조정해야 한다.

## 6. 테스트

```powershell
$env:PYTHONPATH='proactive_v1/runtime/deps'
.\venv\Scripts\python.exe -m pytest -q tests proactive_v1/tests proactive_v2/tests
```

| 테스트 | 범위 |
|---|---|
| `test_package_layout.py` | 새/이전 진입점 `--help`, wrapper 동일성, V1→V2 역의존 없음, 운영 설정값 보존 |
| `test_operations.py` | PIR IDLE/ACTIVE/GRACE, Task 기반 추론, DB 정리, ACK·중복 방지 |
| `test_speech_policy.py` | 서버 VAD 보류, 발화 종료 뒤 재판단, 20초 관측, 재생 직전 재검사 |
| `test_remote_intent.py`, `test_device_recovery.py` | GPU HTTP 요청·재시도·검증, 장애 복구 |
| `test_focus_aware.py`, `test_visual_intent_*.py` | Qwen 결과 처리, 집중 판단, 실시간 호스트 |
| `test_device_runtime.py` | 기기 import에 torch·experiments 불필요 |

`proactive_v1/tests`의 일부 V1/공용 테스트(`test_companion`, `test_task_reminders` 등)는 V2 테스트 helper를 import한다.
Tk GUI 테스트 1건은 이 PC의 전체 실행에서 간헐적으로 실패하고 단독 실행에서는 통과한다.

## 7. 미구현·미검증

- Raspberry Pi 실기기 실행(카메라·마이크·스피커·PIR 배선, `gpiozero` 소스)
- LAN 지연과 20초 관측 유효시간의 실측, 실제 Task의 최종 음성 전달, 하루 이상 연속 동작
- TV·다른 사람 음성 환경, 재생 중 끼어들기 감지
- JHJ 본 앱(wake-word 경로) 통합, `ProactiveService` 상속 분리
