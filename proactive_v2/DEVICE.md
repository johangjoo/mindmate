# MindMate 기기 + GPU PC 실행

기기는 카메라·마이크·스피커, Task 조회, 상황/최신성 검사, 알림 재생과 중복 방지를 맡는다. GPU PC는 영상 3장으로 Qwen 추론만 한다. 기본 정책은 `focus_aware`: 휴대폰·TV·가벼운 집안일 중에는 가끔 말을 걸 수 있고, 강한 집중 근거가 있으면 기다린다.

## 1. GPU PC

저장소 루트에서 실행한다. 기존 CUDA/Qwen 환경과 로컬 모델 준비는 [설치 안내](../docs/setup.md)를 따른다. GPU PC에는 `proactive_v2`, `proactive_v1`(공용 VLM 설정·프로세스)뿐 아니라 현재 backend가 사용하는 `experiments/activity_recognition` 코드도 필요하다. 가상환경·모델 파일·runtime 데이터는 Git으로 옮기지 않는다.

기기와 PC에서만 공유할 무작위 토큰(24자 이상)을 준비한다. 토큰은 저장소에 기록하지 않는다. 아래 `REPLACE_...`는 실제 설정값으로 바꾼다.

```powershell
$env:MINDMATE_VLM_SERVER_TOKEN='REPLACE_WITH_SHARED_RANDOM_TOKEN'
$env:MINDMATE_VLM_MODEL_PATH='D:\models\Qwen3-VL-4B-Instruct'
.\experiments\activity_recognition\.venv\Scripts\python.exe -m proactive_v2.visual_intent_server --host 0.0.0.0 --port 8765
```

실행 Python에는 기존 `requirements-vlm.txt` 환경에 더해 `numpy`와 `opencv-python-headless`가 필요하다(프레임 디코딩/worker 전송). 다른 Python에서 서버를 띄우면 `--python GPU_PYTHON_절대경로`로 worker 환경을 지정한다. Linux에서는 해당 가상환경의 `bin/python`을 사용한다. 서버 명령은 `.env`를 자동으로 읽지 않으므로 위 변수는 실행 환경에 설정한다.

기본 bind는 `127.0.0.1`이다. `--host 0.0.0.0` 사용 시 방화벽에서 기기의 접속만 허용하고 신뢰할 수 있는 LAN/VPN에서 사용한다. HTTP 자체는 암호화되지 않으므로 다른 네트워크 구간에서는 TLS reverse proxy 또는 암호화된 VPN이 필요하다. 외부 공개 서버용 관리 API가 아니다.

모델은 첫 요청에 로드한다. 초기 로딩 중 기기는 응답을 기다리다 재접속할 수 있으며, 로딩 완료 후 새 영상으로 추론을 재개한다. GPU 추론은 하나씩만 처리하고 대기 요청을 무제한 쌓지 않는다.

## 2. 기기

Python 3.10 이상, OpenCV가 읽을 수 있는 카메라, PortAudio가 지원하는 마이크·스피커가 필요하다. Raspberry Pi OS에서는 PortAudio 시스템 라이브러리(예: `libportaudio2`)도 설치되어 있어야 한다. CSI 카메라가 OpenCV 장치로 노출되지 않는 구성에서는 호스트 카메라 어댑터가 필요하다.

```bash
python -m pip install -r requirements.txt -r proactive_v1/requirements-laptop.txt
python -m proactive_v1.setup_models
```

`setup_models`는 CPU 사람 검출용 모델을 내려받는다. 설치/다운로드는 이번 작업에서 새로 실행하지 않았다. GPU 모델·torch·transformers는 기기에 필요하지 않다.

기존 앱과 같은 `.env`에 `OPENAI_API_KEY`, `MINDMATE_SERVER_URL`, `MINDMATE_USER_ID`, `MINDMATE_API_KEY`를 설정한다. API가 사용자별 pending future-tasks를 반환해야 한다. 기기/앱은 같은 사용자와 같은 Task 데이터 원본을 사용해야 한다.

```bash
export MINDMATE_VLM_SERVER_URL='http://GPU_PC_LAN_IP:8765'
export MINDMATE_VLM_SERVER_TOKEN='REPLACE_WITH_SHARED_RANDOM_TOKEN'
python -m proactive_v2.device_runtime
```

`device_runtime`은 콘솔 입력 없이 계속 실행하며 별도 콘솔용 Realtime 연결을 만들지 않는다. SIGTERM/Ctrl+C로 종료한다. 원격 주소/토큰이 없으면 기기에서 CUDA 실행을 시도하지 않고 시작 오류를 낸다. 주소/토큰은 기기의 `.env`에도 둘 수 있다.

기본 장치가 다르면 `proactive_v1/laptop_settings.json`을 로컬 설정 파일로 복사하고 `camera_index`, `microphone_index`, `speaker_index`를 바꾼다. `python -m sounddevice`로 오디오 장치 번호를 확인할 수 있다.

```bash
python -m proactive_v2.device_runtime --devices proactive_v1/laptop_settings.local.json
```

기존 콘솔 실행도 같은 원격 환경변수를 지정한 후 `python main.py --proactive-v2`로 사용할 수 있다. 상시 기기 실행에는 위 `device_runtime`을 사용한다. OS 자동 시작은 이 명령을 서비스 관리자로 실행하고 저장소 루트를 working directory로 지정한다.

## 재실 감지(PIR)와 데이터 보관

`proactive_v2/operations_settings.json`의 `presence`/`retention`으로 설정한다. 기기별 값은 로컬 사본을 만들어
`--operations 경로`로 지정한다. 기본 파일은 센서가 확정되지 않았으므로 `presence.enabled=false`(항상 활성)이다.

- 상태: PIR 감지 중 `ACTIVE`, 마지막 감지 후 `hold_seconds`(기본 600초) 동안 `GRACE`, 그 뒤 카메라가
  사람을 확인하면 확인 시점부터 `absence_confirm_seconds`(기본 60초) 더 유지한다. 확인이 끊기면 `IDLE`.
  단조 시계만 쓰며 상태는 저장하지 않는다. 재시작은 `IDLE`에서 시작하고, 카메라는 `IDLE`을 깨우지 않는다.
- `IDLE`: 카메라·마이크를 열지 않고(Proactive Realtime 입력 전송도 멈춤) GPU 요청을 보내지 않는다.
  들어갈 때 진행 중 분석과 이전 ASK를 무효화한다. Task 전달 이력은 그대로다. Realtime 음성 연결은 유지된다.
- 센서 연결: `source`는 `file`(외부 GPIO 도구가 `0`/`1`을 쓰는 파일) 또는 `gpiozero`(핀 `pin` 명시 필수,
  미검증)이다. 연속 읽기 실패는 감지 없음으로 처리한다. `presence.enabled=true`인데 `source=none`이면 시작하지 않는다.
- `visual_intent_settings.json`의 `inference_requires_task=true`이면 지금 전달 가능한 Task(또는 재생 대기 출력)가
  있을 때만 추론한다. 모델 출력 형식 오류는 해당 분석만 버리고, `max_invalid_results`회 연속이면 다시 연결한다.
- 반복 WAIT는 행동·사유·후보·예측이 바뀔 때만 DB에 쓴다. 하루 1회(가능하면 `IDLE`) 정리: 보류 판단·관측
  7일, 오류가 있는 실행 폴더 30일, 일별 통계 30일, 전달 이력은 일정 종료 후 30일. SENDING/ACCEPTED/UNKNOWN과
  진행 중 Task는 지우지 않는다. 결과는 `operation_stats` 테이블과 `maintenance_complete` 이벤트에 남는다.

## 장애와 출력 정책

- 기기에서 긴 변 640px 이하의 JPEG 세 장만 전송한다. 경로 입력은 받지 않으며 인증, 요청 크기, 영상 크기, 촬영 순서·간격, 응답 ID·정책을 검사한다.
- 촬영 시각은 기기 기준 그대로 유지한다. 느린 응답을 받은 시점으로 관측 나이를 초기화하지 않는다. 관측 유효시간은 `proactive_v2/visual_intent_settings.json`의 `observation_max_age_seconds`(현재 실험값 20초, 코드 기본값 10초)다. 근거는 [README](README.md#관측-유효시간)를 참고한다.
- PC 연결/모델 장애에는 이전 ASK를 폐기하고 최대 30초 간격으로 재시도한다. 새 유효 관측과 최신 Task 조회가 있어야 말한다.
- 카메라/마이크 오류와 5초 이상 입력 중단은 장치를 닫고 다시 연다. 자체 음성 연결도 복구하며 이전 생성 음성 큐를 재사용하지 않는다.
- 실제 재생 직전 집중·사용자 발화·사람 존재·DND·Task 유효성을 다시 확인한다. 전달 완료 ACK가 있어야 중복 방지 기록을 확정한다.
- 사용자 발화는 Realtime 서버 VAD 상태로 판단한다. 소리 크기(RMS)만으로는 막지 않는다. 생성된 음성은 발화 종료·새 관측 같은 일시적 보류를 최대 `voice_recheck_timeout_seconds` 동안 기다린다. 서버 VAD는 사용자 본인과 TV·다른 사람 음성을 구분하지 못한다. 전체 차단 조건은 [README](README.md#발화를-막는-조건)에 있다.
- 실행별 `proactive_v1/runtime/visual-intent-live/.../events.jsonl`은 약 10MiB씩 최대 3개로 순환한다. 재시작마다 새 실행 폴더가 생기므로 오래된 실행 폴더와 SQLite 기록은 운영 시 보관 정책에 맞춰 관리한다.

## 최종 앱에 삽입할 때

이미 카메라·마이크·스피커를 소유한 JHJ 호스트에 합칠 때 독립 `device_runtime`을 동시에 실행하지 않는다. 같은 센서 입력을 `publish_frame`/`agent.ingest`에 전달하고 `start(own_sensors=False)`를 사용한다. 기존 음성 연결을 공유하려면 `voice` 어댑터도 주입한다. 주입한 어댑터의 재연결은 호스트가 담당한다. 세션 상태에는 실제 연결/일반 대화 상태를 연결해야 한다. 이 변경으로 JHJ wake-word 경로와 모바일 API가 자동 연결되지는 않는다.

## 검증 범위

로컬 HTTP 전송·인증·잘못된 결과·Task 재생 차단·연결 복구를 자동 테스트한다. 2026-11-09 실제 GPU의 localhost HTTP 시험에서는 타이핑 영상이 FOCUSED/WAIT(왕복 약 6.05초), 소파 영상이 CASUAL/ASK(약 4.53초)였고 종료 후 GPU 메모리가 반환되었다. 저장된 이미지로 검사했으며 카메라/마이크를 새로 열거나 유료 음성 API를 호출하지 않았다.

실제 기기에서의 LAN 지연, 카메라 시야/조명, 마이크·스피커 반향, 비어 있지 않은 실제 Task의 최종 음성 전달, 하루 이상 연속 동작은 아직 실측하지 않았다. 배치 후에는 집중/휴대폰/TV 상황, PC 연결 해제·복구, 기기 재시작 시 중복 알림을 확인한다.
