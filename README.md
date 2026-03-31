# MindMate Realtime App

이 문서는 `mindmate/realtime_app`의 현재 구조를 기준으로 정리한 설명 문서입니다.  
실제 코드 흐름과 현재 동작 방식을 중심으로 설명합니다.

## 1. 프로젝트 한 줄 요약

`realtime_app`은 OpenAI Realtime API와 WebSocket으로 연결되는 텍스트/음성 클라이언트입니다.  
모델이 필요하다고 판단한 로컬 함수는 `function calling`으로 실행하며,
현재는 아래 세 가지 축을 중심으로 동작합니다.

- Realtime 텍스트/오디오 대화
- 로컬 function tool 실행
- 사용자 프로필, 원문 메시지, 대화 요약을 로컬 DB 계층에 저장

## 2. 현재 상태에서 중요한 사실

현재 구조를 이해할 때 가장 먼저 알아야 하는 점은 아래와 같습니다.

- 이 앱은 `MCP` 기반이 아니라 `Realtime API + function calling` 기반입니다.
- 텍스트 모드와 음성 모드가 분리되어 있습니다.
- 기본 실행 진입점은 `realtime_app/main.py`입니다.
- 모델이 직접 tool을 선택하고, Python 코드가 그 tool을 대신 실행합니다.
- 메모리 저장은 로컬 관계형 DB 계층을 기준으로 정리되어 있습니다.
- 날씨 기능은 실제 `Open-Meteo` API를 사용합니다.
- 현재 날씨와 예보가 분리되어 있습니다.
  - `get_weather`: 현재 날씨
  - `get_daily_weather`: 내일 / 이번 주 예보
- 위치를 말하지 않은 날씨 질문은 기본 지역 `DEFAULT_WEATHER_LOCATION`으로 조회하도록 유도합니다.

## 3. 디렉터리 구조

```text
mindmate/
  README.md
  realtime_app/
    .env
    __init__.py
    config.py
    event_router.py
    local_tools.py
    main.py
    realtime_client.py
    session_config.py
    state.py
    test_realtime_voice.py
    db/
      __init__.py
      db_helper.py
    handlers/
      __init__.py
      function_call_handler.py
      response_handler.py
      session_handler.py
```

## 4. 핵심 파일 설명

### 4.1 실행과 연결

- `realtime_app/main.py`
  텍스트 기반 실행 진입점입니다. 사용자의 콘솔 입력을 받아 `conversation.item.create`와 `response.create`를 전송합니다.

- `realtime_app/realtime_client.py`
  WebSocket 연결, 메시지 수신, 세션 초기화, 재연결을 담당합니다.

- `realtime_app/config.py`
  `.env` 로딩, Realtime 모델 이름, API 키, 음성 설정, 기본 날씨 지역, 로컬 DB 경로 등 공통 설정을 관리합니다.

- `realtime_app/session_config.py`
  `session.update` payload를 만듭니다.  
  여기서 모델 지시문, audio/text modality, tool 목록, VAD 설정이 결정됩니다.

### 4.2 이벤트 처리

- `realtime_app/event_router.py`
  서버에서 받은 이벤트를 타입별 핸들러로 분배합니다.

- `realtime_app/state.py`
  세션 상태와 현재 응답 상태를 여러 모듈이 같이 쓰도록 저장합니다.

- `realtime_app/handlers/session_handler.py`
  `session.created`, `session.updated`를 처리합니다.

- `realtime_app/handlers/response_handler.py`
  텍스트 delta, 오디오 delta, 전사 결과를 누적하고 출력합니다.

- `realtime_app/handlers/function_call_handler.py`
  모델이 만든 `function_call`을 실제 Python 함수로 실행하고,
  결과를 `function_call_output`으로 다시 서버에 돌려줍니다.

### 4.3 로컬 도구와 데이터 저장

- `realtime_app/local_tools.py`
  모델에게 공개되는 tool 설명문과 실제 실행 함수를 담고 있습니다.

- `realtime_app/db/db_helper.py`
  로컬 DB 스키마 생성, 사용자 프로필 저장, 원문 메시지 저장, 대화 요약 저장, 검색을 담당합니다.

- `realtime_app/test_realtime_voice.py`
  마이크 입력과 스피커 출력을 사용하는 수동 음성 테스트 도구입니다.

## 5. 전체 동작 흐름

### 5.1 텍스트 대화 흐름

1. `main.py`가 `RealtimeClient(use_vad=False)`를 생성합니다.
2. `RealtimeClient.connect()`가 OpenAI Realtime WebSocket에 연결합니다.
3. 연결이 열리면 `session_config.build_session_update()` 결과를 서버로 보냅니다.
4. 이 세션에는 `TOOL_DEFINITIONS`가 함께 등록됩니다.
5. 사용자가 콘솔에 텍스트를 입력하면:
   - `conversation.item.create`
   - `response.create`
   순서로 서버에 보냅니다.
6. 일반 텍스트 응답이면 `response_handler.py`가 스트리밍 출력합니다.
7. 모델이 tool이 필요하다고 판단하면 `function_call`이 옵니다.
8. `function_call_handler.py`가 해당 함수를 `local_tools.execute()`로 실행합니다.
9. 실행 결과를 `function_call_output`으로 다시 서버에 보냅니다.
10. 이어서 `response.create`를 한 번 더 보내 모델이 최종 자연어 응답을 생성하게 합니다.

### 5.2 응답 대기 처리

`main.py`는 `response.create` 직전에 `session_state.is_responding = True`를 먼저 켭니다.  
이유는 응답 시작 이벤트가 아주 잠깐 늦게 와도 `you >` 프롬프트가 먼저 다시 뜨지 않게 하기 위해서입니다.

### 5.3 이벤트 로그 처리

`event_router.py`는 등록된 핸들러가 없는 이벤트를 기본적으로 무시하지 않고 확인할 수 있게 설계되어 있습니다.  
다만 실제 실행 중 너무 시끄럽게 보이는 몇몇 이벤트는 `_IGNORED_EVENT_TYPES`에 넣어 로그를 생략하고 있습니다.

## 6. 현재 등록된 tools

현재 세션에 등록되는 주요 tool은 아래와 같습니다.

### 6.1 사용자 / 메모리 관련

- `upsert_user_profile`
  사용자 프로필 생성 및 갱신

- `get_user_profile`
  사용자 프로필 조회

- `save_raw_message`
  원문 메시지 저장

- `save_conversation_summary`
  장기기억용 요약 저장

- `search_conversation_summaries`
  요약 검색

- `search_raw_messages`
  원문 메시지 검색

- `get_user_conversation_context`
  사용자 프로필 + 최근 요약 + 최근 원문을 한 번에 조회

### 6.2 일반 도구

- `get_sensor_data`
  현재는 예시 센서값만 반환

- `get_current_time`
  현재 시각 반환

- `get_weather`
  현재 날씨 조회

- `get_daily_weather`
  내일 또는 이번 주 예보 조회

### 6.3 호환용 alias

아래 함수는 기존 이름과의 호환을 위해 남겨둔 wrapper입니다.

- `save_conversation_memory`
- `get_conversation_history`

실제 내부 구현은 새 구조의 요약 저장/검색 함수로 연결됩니다.

## 7. 날씨 기능 구조

### 7.1 현재 날씨

`get_weather(location)`는 아래 순서로 동작합니다.

1. 입력 지역 문자열 보정
   - 예: `서울` -> `Seoul`
   - 예: `현재 위치` -> `DEFAULT_WEATHER_LOCATION`
2. Open-Meteo geocoding API로 좌표 조회
3. Open-Meteo forecast API의 `current` 파라미터로 현재 날씨 조회
4. 위치 문자열 후처리
   - 예: `대한 민국` -> `대한민국`

### 7.2 예보

`get_daily_weather(period, location=None)`는 아래 규칙을 따릅니다.

- `period="tomorrow"`
  내일 예보 한 건 반환

- `period="week"`
  오늘 포함 7일 예보 목록 반환

위치를 비우면 `DEFAULT_WEATHER_LOCATION`을 사용합니다.

### 7.3 모델 지시문

`session_config.py`에는 날씨 관련 지시가 들어 있습니다.

- 현재 날씨 질문 -> `get_weather`
- 내일 / 이번 주 예보 질문 -> `get_daily_weather`
- 위치가 없으면 기본 지역 사용 가능

즉, 날씨 tool 사용 여부는 문자열 하드코딩 판정이 아니라
`tool 설명문 + session instructions + 모델 판단`의 조합으로 결정됩니다.

## 8. 데이터 저장 구조

현재 메모리 저장은 `realtime_app/db/db_helper.py` 기준의 로컬 관계형 DB 계층으로 관리합니다.

### 8.1 테이블

#### `users`

사용자 기본 정보 저장

- `user_id`
- `name`
- `age`
- `job`
- `persona`
- `profile_json`
- `created_at`
- `updated_at`

#### `conversation_summaries`

장기기억용 요약 저장

- `summary_id`
- `user_id`
- `interaction_id`
- `category`
- `summary_text`
- `tasks_json`
- `keywords_json`
- `source_message_ids_json`
- `importance`
- `status`
- `supersedes_summary_id`
- `metadata_json`
- `created_at`
- `updated_at`

#### `raw_messages`

원문 대화 로그 저장

- `message_id`
- `user_id`
- `interaction_id`
- `role`
- `content`
- `sequence_no`
- `metadata_json`
- `created_at`

### 8.2 생성 방식

DB 연결 시 `_initialize_schema()`가 실행되고,
`CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`를 사용하기 때문에
앱을 다시 실행한다고 테이블이 새로 덮어써지지 않습니다.

### 8.3 설계 의도

이 DB 구조는 메모리를 세 가지 층으로 나누는 방향으로 설계되어 있습니다.

- 사용자 기본 정보 -> `users`
- 장기기억용 요약 / 할 일 / 검색 키워드 -> `conversation_summaries`
- 실제 대화 원문 -> `raw_messages`

즉 지금 `realtime_app`은
원문 로그와 장기기억을 분리해 관리하는 관계형 저장 구조를 중심으로 정리된 상태입니다.

## 9. 환경 변수

`realtime_app/config.py`가 `.env`를 읽어 아래 값을 사용합니다.

### 필수

- `OPENAI_API_KEY`
  Realtime API 연결에 필요

### 자주 쓰는 선택값

- `OPENAI_REALTIME_MODEL`
  기본값: `gpt-realtime-mini`

- `OPENAI_VOICE`
  기본값: `alloy`

- `DEFAULT_WEATHER_LOCATION`
  기본값: `Seoul`
  위치 없는 날씨 질문의 기본 조회 지역

- `MINDMATE_DB_PATH`
  로컬 DB 파일 경로

### 레거시 / 호환용 설정

아래 값은 현재 핵심 구조와 별개로
기존 함수명 호환이나 확장 가능성을 위해 남아 있습니다.

- `REDIS_HOST`
- `REDIS_PORT`
- `MONGO_URI`
- `MONGO_DB_NAME`

## 10. 실행 방법

### 10.1 텍스트 모드

프로젝트 루트에서:

```bash
python -m mindmate.realtime_app.main
```

또는 앱 폴더 기준으로:

```bash
python main.py
```

### 10.2 음성 테스트

```bash
python -m mindmate.realtime_app.test_realtime_voice
```

또는:

```bash
python test_realtime_voice.py
```

## 11. 필요한 패키지

최소 필요 패키지:

```bash
pip install websocket-client python-dotenv
```

음성 테스트까지 포함하면:

```bash
pip install pyaudio
```

현재 날씨와 예보는 표준 라이브러리 `urllib`를 사용하므로
별도의 날씨 전용 패키지는 필요하지 않습니다.

## 12. 현재 알려진 동작 특성

### 12.1 `response.done` 미리보기 로그

`response_handler.py`는 응답 완료 시 전체 문장을 다시 다 찍지 않고,
앞부분 80자만 preview로 출력합니다.  
따라서 콘솔에 `...`이 보이더라도 응답이 잘린 것이 아니라
완료 로그를 짧게 요약한 것입니다.

### 12.2 기본 지역 사용

사용자가 `지금 날씨가 어때?`처럼 위치를 말하지 않으면
모델은 기본 지역을 사용하거나 위치를 되물을 수 있습니다.  
현재는 기본 지역 사용을 더 강하게 유도하고 있지만,
최종 선택은 여전히 모델이 합니다.

### 12.3 오디오 modality

현재 텍스트 모드에서도 세션 modality는 `["text", "audio"]`입니다.  
그래서 텍스트 응답만 보더라도 오디오 관련 이벤트가 함께 발생할 수 있습니다.

## 13. 확장 포인트

### 13.1 tool 추가

새 tool을 추가하려면 `local_tools.py`에서 두 가지를 같이 해야 합니다.

1. `TOOL_DEFINITIONS`에 설명문과 파라미터 스키마 추가
2. 같은 이름으로 실제 Python 함수 구현

### 13.2 프롬프트 조정

모델이 특정 tool을 더 적극적으로 쓰게 하려면
`session_config.py`의 `_INSTRUCTIONS`를 조정하면 됩니다.

### 13.3 저장 구조 확장

DB를 더 늘리고 싶다면 `db_helper.py`의 `_initialize_schema()`에 테이블을 추가하고,
동일한 패턴으로 CRUD 함수를 분리하면 됩니다.

예시:

- 메모리 태그 테이블
- 첨부파일 메타데이터 테이블
- 감정 분석 결과 테이블
- 사용자 설정 테이블

### 13.4 UX 개선

현재 텍스트 모드는 콘솔 기반이며 단순합니다.
향후 아래 개선이 가능합니다.

- slash command 추가
- 대화 히스토리 표시 개선
- 응답 완료 로그 스타일 개선
- tool 실행 로그 가독성 향상

## 14. 빠른 구조 요약

- Realtime WebSocket 클라이언트는 `realtime_app/realtime_client.py`
- 텍스트 실행 진입점은 `realtime_app/main.py`
- 세션 지시문과 tool 등록은 `realtime_app/session_config.py`
- 모델이 부를 tool은 `realtime_app/local_tools.py`
- function call 실행은 `handlers/function_call_handler.py`
- 응답 출력은 `handlers/response_handler.py`
- 공용 상태는 `state.py`
- DB 계층은 `db/db_helper.py`
- 날씨는 Open-Meteo
- 현재 날씨: `get_weather`
- 내일/주간 예보: `get_daily_weather`
- 위치 없는 날씨 질문은 `DEFAULT_WEATHER_LOCATION` 사용 가능

지금 `realtime_app`은
`Realtime 연결`, `tool 호출`, `로컬 메모리 계층`, `실제 날씨 API`, `텍스트/음성 테스트`
까지 연결된 상태이며, 이후 작업은 주로 `프롬프트 품질`, `tool 추가`, `UX 개선`, `메모리 정책 정교화`
방향으로 이어가면 됩니다.
