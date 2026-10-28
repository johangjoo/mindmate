# 본 앱의 Qwen3-VL 휴식 근거 기반 알림

프로젝트 루트 `D:\Mind\mindmate`에서 실행한다.

```powershell
.\venv\Scripts\python.exe main.py --proactive
```

기본 실행은 비활성화다. `vlm_settings.json`의 `enabled` 또는 `--proactive`로 켜고,
`--no-proactive`로 강제 비활성화한다. 실행 중 `/proactive status`는 상태,
`/proactive off`는 카메라·마이크·VLM·전용 음성 세션 종료다. 다시 켤 때는 앱을 재실행한다.
허락 질문이 실제 재생된 뒤 음성 또는 콘솔 YES/NO로 답한다.
기존 버튼 호스트는 `service.runtime.handle_event`의 permission 계약을 그대로 사용할 수 있다.

## 실행 구조와 환경

`main.py → ProactiveService → LaptopSensors(단일 카메라/마이크)`가 원본 프레임을 공유한다.
`LatestFrame → VLMProcess → QwenSceneBackend`는 별도 프로세스에서 모델을 한 번 로딩하고
최신 이미지 하나씩 처리한다. 추론 중 들어오는 프레임은 단일 슬롯을 교체하며 대기열을 만들지 않는다.
`TemporalContext → RestEvidencePredictor → ProactiveAgent → PermissionManager → LaptopVoice`로 연결된다.
기존 원격 기억 API, SQLite 후보/응답/재생 ACK, 거절/미응답 제한, 완료 동기화와 재시작 복구를 사용한다.

원래 본 앱은 텍스트 콘솔이며 스피커 재생기가 없었다. 기존 `LaptopVoice`의 별도 Realtime
음성 세션을 서비스에서 재사용한다. 일반 본 앱 응답과 모드 전환, 입력 직후 15초에는 개입을
보류한다. 사용자 입력 시작과 음성 시작은 같은 lock을 사용한다. 질문/알림 생성 완료와
실제 PCM 재생 완료는 별도다. 재생 중과 에코 꼬리 구간에는 마이크 입력을 폐기한다.
일반 대화 자체를 새로운 음성 UI로 바꾸지는 않는다.

검증한 worker는 `experiments/activity_recognition/.venv/Scripts/python.exe`이다.
PyTorch **2.8.0+cu128**, Transformers **4.57.1**, Accelerate **1.11.0**,
bitsandbytes **0.48.2**, **NF4 4-bit + double quantization + FP16 계산 + SDPA**를 사용한다.
모델은 **Qwen/Qwen3-VL-4B-Instruct**이며 2B/CPU 폴백은 없다.
bitsandbytes는 `proactive_v1/runtime/vlm-deps`에서만 공급하며 기존 venv는 수정하지 않았다.
가중치/로그/임시 파일은 모두 `proactive_v1/runtime` 아래에 있고 Git에서 제외된다.
worker 실행 파일 경로는 설정으로 바꿀 수 있다. 새 환경의 버전 목록은 `requirements-vlm.txt`다.

## 정책과 조정

- `VLMSettings` 초기 정책: 관측 수집 1초, 분석 요청 최소 간격 3초, 최근 15초에서
  서로 다른 시각 5개 중 4개 명확한 근거, 최소 관측 기간 12초.
- 이 GPU에서 실제 추론이 3초를 초과했다. 제공한 **운영 JSON은 창 60초, 결과 TTL 10초,
  최대 관측 간격 10초**로 조정했다. 5번째 결과 도착 시 첫 캡처의 나이까지 포함한다.
  기본 정책이 최적이라는 의미가 아니며 사용자 데이터로 조정해야 한다.
- 10초보다 늦은 결과, 역순/중복/미래 관측은 현재 판단에 적용하지 않는다.
  10초 초과 간격은 누적을 새로 시작한다. 느린 장치에서는 충분한 표본이 쌓이지 않아 WAIT할 수 있다.
- 화면 응시/잠깐 손을 뗌/정지/눈 감음은 휴식의 근거가 아니다. 최신 관측 자체가 명확한 휴식이어야 한다.
  작업 근거·부재·다중 인물·관측 오류는 과거 누적을 끊는다. 구문상 정상 JSON은 인식 정답이 아니다.
- `dnd_start`, `dnd_end`는 `HH:MM`, 기본 시간대는 UTC+9이다. 빈 값은 DND 미사용,
  같은 시작/종료는 하루 종일 DND다. 빈도/거절/미응답 설정은 기존 `settings.json`을 사용한다.
- 긴급 알림의 휴식 우회 정책은 이 서비스에서 켜지 않는다. 기존 일반 알림 모듈은 유지한다.

## 저장과 실패 처리

사용자 ID 해시별 `runtime/vlm-agent-*.sqlite3`에 기존 후보·판단·응답과
`scene_observations`(실제 캡처 시각, 수신 시각, 적용 여부, 관측 행동, 휴식/작업 해석,
자연어, 모델 ID, 지연/VRAM)을 저장한다. 결정 로그에는 사용한 관측 시각 목록과 휴식 근거
개수가 포함된다. 재시작 시 미전달 후보는 복원하지만 과거 휴식 누적은 복원하지 않는다.
원본 영상과 음성 파일은 저장하지 않는다. 일반 운용 마이크는 기존 Realtime 경로로 전송된다.

카메라 공유가 이미 있는 호스트는 `start(own_sensors=False)`를 사용하고
`publish_frame(frame_bgr, captured_at)` 및 `agent.ingest(SensorSnapshot(...))`로 공급한다.
이때 센서 장치를 추가로 열지 않는다. 카메라 불량 서명은 기존 실험 자산을 데이터로 읽고,
실험/본 앱 모두 공통 `frame_quality.py` 검사기를 사용한다. 알려지지 않은 차단 화면까지
완벽하게 검출한다는 보장은 없다.

VLM timeout/OOM/프로세스 종료/파싱 실패는 WAIT로 처리하며 일반 본 앱을 종료하지 않는다.
OOM 종류는 상태에 남긴다. 재시도는 서비스 재시작으로 명시적으로 수행한다.

## 검증 범위

실제 실행 수치와 제한은 `VLM_VERIFICATION.md`에 기록한다. 활동 전환 모델은 구현하지 않았다.
향후 `scene_observations`의 시간순 원본 근거를 입력으로 새 전환 탐지기를 붙이고,
휴식 누적 판단과 독립적으로 평가할 수 있다.
