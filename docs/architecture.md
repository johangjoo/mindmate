# 구현별 책임

## 기본 콘솔과 Realtime

`main.py`가 옵션·입력·정상 종료를 처리하고 `realtime_client.py`가 WebSocket 연결과 `session.update`를 관리한다. `event_router.py`와 `handlers/`가 텍스트/오디오 응답 이벤트 및 function call을 분배한다. 기본 콘솔은 키보드 입력이며, 오디오 응답 이벤트 수신과 실제 스피커 재생은 서로 다르다.

`tool_definitions.py`는 모델에 공개하는 도구 스키마, `local_tools.py`는 실제 함수 매핑이다. `google_calendar_helper.py`는 OAuth Calendar, `weather.py`는 Open-Meteo 호출을 담당한다. `auto_persistence.py`는 설정에 따라 발화와 세션을 외부 Memory API에 저장한다. 인증은 `config.py`가 환경/.env에서 읽는다.

## Task와 Memory

- `db/remote_memory_helper.py`: 사용자·세션·facts·Task·memory-block 등에 대한 HTTP 클라이언트. Memory API 주소·사용자 ID·API key가 필요하다.
- `proactive_v1/future_tasks.py`, `task_notifications.py`: 기본 V1/V2 공통 Task 조회·알림 시각·중요도·설정 정책. 기존 `memory.py`는 장기기억 adapter와 허락 질문 실험에 유지한다.
- `proactive_v1/storage.py`: Agent 결정, 허락 상태, 출력 ACK, 관측을 SQLite에 기록한다. 일반 실행과 테스트 Task 실행은 DB를 분리한다.

이 저장소에서는 FastAPI 앱이나 Memory 서버의 ORM/DB 배포 코드를 찾지 못했다. HTTP endpoint를 사용하는 클라이언트를 FastAPI 서버 구현으로 표시하지 않는다. 외부 서버 배포·인증 발급은 별도 준비 항목이다.

## 선제 알림 실행 경로

| 경로 | 관측·판단 | 출력 |
|---|---|---|
| `main.py --proactive-v1` | HouseholdContext 고정 규칙, FutureTaskMemory/Detector | 허락 없는 DIRECT 알림 |
| `main.py --proactive` | ProactiveService, 단일 프레임 관측, TemporalContext/RestEvidencePredictor | ProactiveAgent·LaptopVoice |
| `main.py --visual-intent` | VisualIntentLiveService, B10FrameBuffer, VisualIntentProcess, Estimator/Bridge | 같은 Task·허락·안전·ACK 인터페이스 |

`proactive_v1/laptop_sensors.py`가 카메라·마이크를 읽고 `laptop_voice.py`가 Realtime 입력/재생을 처리한다. `agent.py`, `permission.py`, `output.py`, `runtime.py`가 질문 예약·YES/NO/UNKNOWN·미응답·중복 방지·재생 확인을 연결한다. `dashboard.py`, `tuning_panel.py`는 V1의 Tk GUI다.

V2 Visual Intent 의미 판단은 단일 Qwen3-VL-4B이다. `proactive/app/hardware.py`와 기존 사람 존재 센서를 재사용한다. 아바타와 독립 센서 앱은 배포에서 제거했다.

## 경로와 보존

V1 worker가 `experiments/activity_recognition/vlm_ab/root_cause_backend.py`와 데이터/프레임 유틸리티를 import한다. 연구 코드가 운영 경로 일부이므로 이 디렉터리를 이동하지 않았다. 독립 모듈 분리는 별도 리팩터링과 회귀가 필요하다.

일반 설정 JSON은 공개하고 실제 DB·모델·런타임 의존성은 `runtime/`에 남긴다. worker Python은 `vlm_settings.json`의 `python_executable`, 4B 가중치는 `MINDMATE_VLM_MODEL_PATH`로 지정한다. 상대 모델 경로는 셸 위치가 아닌 저장소 루트 기준이다. 빈 값이면 기존 기본 로딩 동작을 유지한다.

V1 `rule_service.py`는 기존 단일 프레임 호스트를 재사용하고 `household.py`의 JSON 관측/고정 규칙과 `future_tasks.py`의 날짜 검사를 결합한다. 서버 GET은 센서 lock 밖에서 실행하며 재생 직전에 다시 조회한다. `ready_only`는 시각 확정 여부일 뿐 현재 알릴 시간인지 판단하는 필터가 아니다.

V2 실사용 호스트도 같은 FutureTaskMemory/Detector와 TaskDirectPolicy, 기존 V1 사용자별 SQLite를 사용한다. 시각 판정과 V2의 후속 대화는 유지한다. 테이블의 역할과 로컬 설정은 [공통 Task 알림](task-reminders.md)을 참고한다.
