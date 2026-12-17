# Src

음성 클라이언트 런타임의 중심입니다.
wakeword 감지 → Realtime 세션 시작 → 대화 → 원문 저장 흐름을 담당합니다.

---

## 실행 흐름

```
main.py 시작
  ├── config 로드 (.env + settings/assistant_profile.*.json)
  ├── memory_server_client.verify()  →  사용자 존재 확인
  └── wakeword 대기 루프
        ↓ 호출어 감지
        memory_server_client.get_memory_pack()  →  active character memory pack 조회
        build_instructions()  →  동적 세션 프롬프트 생성
        set_default_location()  →  날씨 도구 기본 위치 설정
        RealtimeClient.connect()  →  OpenAI Realtime WebSocket 연결
        run_console_session()  →  마이크 입력 전송 / 응답 오디오 재생
        대화 종료 후 wakeword 대기로 복귀
```

---

## 주요 파일

| 파일 | 역할 |
|------|------|
| `main.py` | 진입점. wakeword 감지 루프, 세션 초기화, 메모리 서버 연동 |
| `config.py` | `.env` + 프로필 JSON 로드. `AppConfig`, `AssistantProfile` 데이터클래스 |
| `console_session.py` | Realtime 이벤트 처리. 오디오 출력, 함수 호출(tool use), idle 타이머 |
| `realtime_client.py` | OpenAI Realtime WebSocket 통신. PCM16 오디오 스트리밍 |
| `session_prompt.py` | DB 컨텍스트 → 동적 세션 지시문 생성 (`build_instructions`) |
| `memory_server_client.py` | FastAPI 메모리 서버 HTTP 클라이언트 |
| `tts_client.py` | 외부 TTS 연결, 모델과 출력 언어 확인, PCM 스트리밍 |
| `ui_bridge.py` | Pi 화면 HTTP/WebSocket, 상태 동기화와 캐릭터 선택 요청 |
| `console_input.py` | 서비스에서는 비활성인 터미널 명령 입력 |
| `spoken_response.py` | 외부 TTS용 발화 지시문 및 텍스트 정리 |
| `tools.py` | Realtime 함수 도구 정의 및 대화별 접근 제한 |

---

## 하위 폴더

| 폴더 | 역할 |
|------|------|
| `audio/` | 마이크·스피커 입출력, 장치 해석 |
| `wakeword/` | wakeword 감지 엔진 추상화 (sherpa / porcupine) |

---

## 도구 (tools.py)

Realtime API 세션에 등록되는 함수 도구입니다.

| 도구 | 설명 |
|------|------|
| `search_web` | 최신 정보 확인에 필요한 공개 검색어만 인증된 서버로 전송. 문서 전용 대화에서는 사용 불가 |
| `get_user_profile`, `recall_memory`, `list_diaries`, `list_tasks` | 계정 프로필·기억·일기·일정 조회 |
| `end_session` | 대화 종료 |
| `get_current_time` | 현재 날짜·시각 반환 |
| `get_weather` | 현재 날씨 조회 (open-meteo, API 키 불필요) |
| `get_daily_weather` | 일별 날씨 예보 조회 |
| `get_sensor_data` | 온도·습도·조도 센서 값 (라즈베리파이 미연결 시 mock 값) |

---

## 세션 프롬프트 동적 생성 (`session_prompt.py`)

memory server의 character memory pack을 읽어 아래 항목을 프롬프트에 삽입합니다.

- `robot_name`: 로봇 호출명
- `user_name`: 사용자 이름
- `persona`: 말투·성격 지시문
- `age`, `job`, `living_info`: 사용자 배경 정보
- `location`: 날씨 도구 기본 위치
- active character `system_prompt`와 `switch_rules`
- shared memory, character-private memory, reflection 요약

---

## 환경 변수 (`.env`)

| 변수 | 설명 |
|------|------|
| `OPENAI_API_KEY` | OpenAI API 키 (필수) |
| `OPENAI_REALTIME_MODEL` | 사용할 Realtime 모델 ID (기본 `gpt-realtime-2.1`) |
| `OPENAI_REALTIME_REASONING_EFFORT` | 콘솔 Realtime 추론 강도 (기본 `medium`) |
| `OPENAI_TRANSCRIBE_MODEL` | 트랜스크립션(STT) 모델 ID (기본 `gpt-4o-mini-transcribe`) |
| `MINDMATE_PROFILE` | 프로필 이름 (`pc` 또는 `pi`) |
| `MINDMATE_USER_ID` | 서버에 등록된 사용자 ID |
| `MINDMATE_SERVER_URL` | 서버 HTTPS 주소 (예시 `https://api.example.invalid`) |
| `MINDMATE_API_KEY` | 서버에서 계정별로 발급한 인증 키 |
| `MINDMATE_PROMPT_LOG_DIR` | 콘솔 프롬프트 저장 경로. 기본은 저장 안 함. 지정하면 개인 기억·지침이 포함될 수 있으므로 저장소 밖의 비공개 폴더를 사용한다. |
| `MINDMATE_CHARACTER_ID` | active character ID (기본 `study`, 예: `study` 또는 `cooking`) |
| `PICOVOICE_ACCESS_KEY` | Porcupine 엔진 사용 시에만 필요 |
