# MindMate Realtime App

`mindmate/realtime_app`는 OpenAI Realtime API와 WebSocket으로 연결되는 실시간 대화 클라이언트입니다.  
현재 프로젝트는 "사용자 발화 수집 -> Realtime 응답 생성 -> 발화 자동 저장 -> 원격 메모리 API를 통한 DB 저장" 흐름을 중심으로 동작합니다.

## 프로젝트 한 줄 요약

- `realtime_app`는 대화를 처리하는 클라이언트입니다.
- 메모리 저장은 앱이 DB에 직접 붙지 않고, 원격 메모리 API에 JSON 요청을 보내는 방식입니다.
- 사용자가 말하면 발화가 자동으로 `interactions`에 저장됩니다.

## 현재 구조

```text
사용자 입력 / 음성 전사
        ->
realtime_app/main.py, handlers/response_handler.py
        ->
auto_persistence.py
        ->
local_tools.py 의 ingest_text
        ->
db/remote_memory_helper.py
        ->
원격 메모리 API 서버
        ->
MongoDB
```

즉 이 프로젝트는 "대화 클라이언트"와 "저장 서버"가 분리된 구조입니다.

## 디렉터리 구조

```text
mindmate/
  README.md
  realtime_app/
    .env
    __init__.py
    auto_persistence.py
    config.py
    event_router.py
    local_tools.py
    main.py
    realtime_client.py
    session_config.py
    state.py
    db/
      __init__.py
      db_helper.py
      remote_memory_helper.py
    handlers/
      __init__.py
      function_call_handler.py
      response_handler.py
      session_handler.py
```

## 핵심 파일 설명

### 실행과 연결

- [main.py](/d:/Mind/mindmate/realtime_app/main.py)
  텍스트 실행 진입점입니다. 콘솔 입력을 받아 Realtime API로 보냅니다.

- [realtime_client.py](/d:/Mind/mindmate/realtime_app/realtime_client.py)
  OpenAI Realtime API WebSocket 연결, 수신, 재연결을 담당합니다.

- [config.py](/d:/Mind/mindmate/realtime_app/config.py)
  `.env`를 읽어 API 키, 모델, 음성, 메모리 백엔드, 원격 API 주소 같은 공통 설정을 관리합니다.

- [session_config.py](/d:/Mind/mindmate/realtime_app/session_config.py)
  `session.update` payload를 만들고, 모델에게 어떤 tool을 노출할지 정합니다.

### 이벤트 처리

- [event_router.py](/d:/Mind/mindmate/realtime_app/event_router.py)
  Realtime 이벤트를 타입별 핸들러로 분배합니다.

- [state.py](/d:/Mind/mindmate/realtime_app/state.py)
  세션 상태, 현재 응답 상태, 누적 텍스트를 공유합니다.

- [handlers/session_handler.py](/d:/Mind/mindmate/realtime_app/handlers/session_handler.py)
  `session.created`, `session.updated`를 처리합니다.

- [handlers/response_handler.py](/d:/Mind/mindmate/realtime_app/handlers/response_handler.py)
  텍스트 delta, 오디오 delta, 전사 완료 이벤트를 처리합니다.

- [handlers/function_call_handler.py](/d:/Mind/mindmate/realtime_app/handlers/function_call_handler.py)
  모델이 만든 function call을 실제 Python 함수로 실행하고 결과를 다시 서버에 돌려줍니다.

### 자동 저장과 DB 연결

- [auto_persistence.py](/d:/Mind/mindmate/realtime_app/auto_persistence.py)
  사용자 발화가 확정되면 자동으로 저장을 예약하거나 즉시 저장합니다.

- [local_tools.py](/d:/Mind/mindmate/realtime_app/local_tools.py)
  모델이 사용할 수 있는 tool 정의와 실행 함수를 담고 있습니다.

- [db/remote_memory_helper.py](/d:/Mind/mindmate/realtime_app/db/remote_memory_helper.py)
  원격 메모리 API 서버에 HTTP JSON 요청을 보내는 계층입니다.

- [db/db_helper.py](/d:/Mind/mindmate/realtime_app/db/db_helper.py)
  로컬 SQLite 백엔드입니다. 현재 기본 실행은 원격 API 모드 기준으로 정리되어 있습니다.

## 전체 동작 흐름

### 1. 텍스트 입력

1. [main.py](/d:/Mind/mindmate/realtime_app/main.py)가 사용자 입력을 받습니다.
2. 입력을 `conversation.item.create`로 Realtime API에 전송합니다.
3. 동시에 [auto_persistence.py](/d:/Mind/mindmate/realtime_app/auto_persistence.py)가 자동 저장을 예약합니다.
4. 자동 저장은 [local_tools.py](/d:/Mind/mindmate/realtime_app/local_tools.py)의 `ingest_text`를 호출합니다.
5. `ingest_text`는 [db/remote_memory_helper.py](/d:/Mind/mindmate/realtime_app/db/remote_memory_helper.py)를 통해 원격 메모리 API에 `POST /users/{user_id}/ingest-text` 요청을 보냅니다.
6. 서버가 MongoDB `interactions` 컬렉션에 하루치 대화 원문을 누적 저장합니다.
7. Realtime API 응답은 [handlers/response_handler.py](/d:/Mind/mindmate/realtime_app/handlers/response_handler.py)가 출력합니다.

### 2. 음성 입력

1. 사용자가 말하면 서버가 전사를 수행합니다.
2. `conversation.item.input_audio_transcription.completed` 이벤트가 도착합니다.
3. [handlers/response_handler.py](/d:/Mind/mindmate/realtime_app/handlers/response_handler.py)가 전사문을 출력합니다.
4. 같은 시점에 [auto_persistence.py](/d:/Mind/mindmate/realtime_app/auto_persistence.py)가 자동 저장을 수행합니다.

### 3. 모델의 tool 호출

1. 모델이 필요하다고 판단하면 function call을 만듭니다.
2. [handlers/function_call_handler.py](/d:/Mind/mindmate/realtime_app/handlers/function_call_handler.py)가 이를 받습니다.
3. [local_tools.py](/d:/Mind/mindmate/realtime_app/local_tools.py)의 `execute(name, arguments)`가 실제 함수를 실행합니다.
4. 실행 결과를 `function_call_output`으로 다시 Realtime API에 보냅니다.

## DB 연결 방식

현재 기본 구조는 "원격 API 백엔드"입니다.

- 앱은 DB에 직접 붙지 않습니다.
- 앱은 메모리 API 서버에 JSON 요청을 보냅니다.
- 서버가 MongoDB에 저장하거나 조회합니다.

즉 현재 저장은 아래처럼 이뤄집니다.

```text
realtime_app
-> HTTP JSON 요청
-> MEMORY_API_BASE_URL
-> FastAPI 서버
-> MongoDB
```

### 저장 시 쓰는 대표 엔드포인트

- `POST /users`
- `GET /users`
- `GET /users/{user_id}`
- `POST /users/{user_id}/ingest-text`
- `GET /users/{user_id}/interactions`
- `POST /users/{user_id}/diaries`
- `GET /users/{user_id}/diaries`
- `POST /users/{user_id}/tasks`
- `GET /users/{user_id}/tasks`
- `GET /users/{user_id}/context`

### 자동 저장이 실제로 쓰는 엔드포인트

현재 자동 저장은 사용자 발화를 `interactions`에 저장합니다.

- 내부 호출 함수: `ingest_text`
- 실제 HTTP 요청: `POST /users/{user_id}/ingest-text`

## 사용자 식별 방식

이 프로젝트에서는 사용자 식별자가 두 층으로 보일 수 있습니다.

- 앱 내부 기본 사용자 키
  - 예: `user_001`
- 서버가 실제로 쓰는 사용자 ID
  - 예: Mongo ObjectId 문자열

앱은 내부적으로 `user_001` 같은 기본 키를 사용할 수 있고, 원격 메모리 API helper가 사용자 목록을 조회해 실제 `user_id`로 해석한 뒤 저장 요청을 보냅니다.

즉 로그에 `user=user_001`이 보여도, 서버 저장은 실제 `user_id` 기준으로 처리됩니다.

## 현재 등록된 tool 목록

현재 모델이 사용할 수 있는 tool은 아래 13개입니다.

### 사용자 / 메모리 관련

- `create_user_profile`
  사용자 프로필 생성

- `list_user_profiles`
  저장된 사용자 목록 조회

- `get_user_profile`
  특정 사용자 프로필 조회

- `ingest_text`
  하루치 대화 원문을 `interactions`에 누적 저장

- `list_interactions`
  대화 원문 목록 조회

- `create_diary`
  하루 diary 저장

- `list_diaries`
  diary 목록 조회

- `create_task`
  하루 task 저장

- `list_tasks`
  task 목록 조회

- `get_user_context`
  사용자 정보와 최근 interactions, diaries, tasks를 한 번에 조회

### 일반 유틸

- `get_sensor_data`
  예시 센서 데이터 반환

- `get_current_time`
  현재 날짜와 시간 반환

- `get_weather`
  현재 날씨 조회

- `get_daily_weather`
  내일 또는 주간 예보 조회

## tool 함수 상세

### `create_user_profile`

함수:
- `create_user_profile(user_name, age=None, birth_date=None, persona=None, robot_name=None, job=None, living_info=None, location=None)`

역할:
- 새 사용자 생성
- 원격 메모리 API의 `POST /users`와 대응

### `list_user_profiles`

함수:
- `list_user_profiles()`

역할:
- 전체 사용자 목록 조회

### `get_user_profile`

함수:
- `get_user_profile(user_id)`

역할:
- 특정 사용자 프로필 조회

### `ingest_text`

함수:
- `ingest_text(user_id, raw_text, interaction_date=None)`

역할:
- 사용자 발화 원문을 하루치 `interactions` 문서에 누적 저장

### `list_interactions`

함수:
- `list_interactions(user_id, limit=20, interaction_date=None)`

역할:
- 저장된 대화 원문 조회

### `create_diary`

함수:
- `create_diary(user_id, diary_text, diary_date=None)`

역할:
- diary 저장

### `list_diaries`

함수:
- `list_diaries(user_id, limit=20, diary_date=None)`

역할:
- diary 조회

### `create_task`

함수:
- `create_task(user_id, task_text, task_date=None)`

역할:
- task 저장

### `list_tasks`

함수:
- `list_tasks(user_id, limit=20, task_date=None)`

역할:
- task 조회

### `get_user_context`

함수:
- `get_user_context(user_id, interaction_limit=10, diary_limit=10, task_limit=10)`

역할:
- 사용자 프로필과 최근 대화/diary/task를 한 번에 조회

### `get_sensor_data`

함수:
- `get_sensor_data(sensor_type="all")`

역할:
- 온도, 습도, 조도 mock 데이터 반환

### `get_current_time`

함수:
- `get_current_time()`

역할:
- 현재 날짜, 시간, 요일 반환

### `get_weather`

함수:
- `get_weather(location)`

역할:
- 지정 지역 현재 날씨 조회
- Open-Meteo API 사용

### `get_daily_weather`

함수:
- `get_daily_weather(period, location=None)`

역할:
- `tomorrow` 또는 `week` 기준 예보 조회

## 자동 저장 규칙

현재 자동 저장은 "사용자 발화" 기준입니다.

- 텍스트 입력 시 자동 저장
- 음성 전사 완료 시 자동 저장
- assistant 응답은 현재 자동 저장 대상이 아닙니다

자동 저장 설정은 [config.py](/d:/Mind/mindmate/realtime_app/config.py)에서 읽습니다.

- `AUTO_SAVE_USER_UTTERANCES=true`
  사용자 발화 자동 저장 켜기

## 환경 변수

[config.py](/d:/Mind/mindmate/realtime_app/config.py)가 `.env`에서 아래 값을 읽습니다.

### 필수

- `OPENAI_API_KEY`
  Realtime API 연결용 키

### 자주 쓰는 설정

- `OPENAI_REALTIME_MODEL`
  기본값: `gpt-realtime-mini`

- `OPENAI_VOICE`
  기본값: `alloy`

- `REALTIME_MEMORY_BACKEND`
  메모리 백엔드 종류
  - `remote_api`: 원격 메모리 API 사용
  - `sqlite`: 로컬 SQLite 사용

- `MEMORY_API_BASE_URL`
  원격 메모리 API 주소
  예: `https://mindmate.brewertranslator.cloud`

- `MEMORY_API_TIMEOUT_SECONDS`
  원격 요청 타임아웃

- `AUTO_SAVE_USER_UTTERANCES`
  사용자 발화 자동 저장 여부

- `DEFAULT_WEATHER_LOCATION`
  위치 없는 날씨 질문의 기본 조회 지역

## 실행 방법

프로젝트 루트에서:

```bash
python -m mindmate.realtime_app.main
```

또는 앱 폴더에서:

```bash
python main.py
```

## 저장 확인 방법

원격 API 모드에서는 로컬 Compass보다 Swagger 확인이 더 쉽습니다.

### 1. 사용자 확인

- `GET /users`

여기서 `user_name`과 실제 `user_id`를 확인합니다.

### 2. 대화 원문 확인

- `GET /users/{user_id}/interactions`

여기서 `interaction_date`를 함께 넣으면 특정 날짜 원문을 볼 수 있습니다.

### 3. 전체 문맥 확인

- `GET /users/{user_id}/context`

이 응답 안에는
- `user`
- `recent_interactions`
- `recent_diaries`
- `recent_tasks`
가 함께 들어 있습니다.

## 발표용 핵심 요약

이 프로젝트는 "실시간 대화 클라이언트"와 "메모리 저장 서버"가 분리된 구조입니다.

- 클라이언트는 OpenAI Realtime API와 대화합니다.
- 사용자가 말하면 발화를 자동으로 저장합니다.
- 저장은 앱이 DB에 직접 쓰는 게 아니라 원격 메모리 API에 JSON 요청을 보내는 방식입니다.
- 서버가 MongoDB에 실제 저장을 담당합니다.

즉 발표에서는 아래 한 문장으로 설명하면 됩니다.

"사용자 발화가 들어오면 realtime_app이 이를 Realtime API로 보내 대화를 처리하고, 동시에 자동 저장 모듈이 원격 메모리 API를 호출해 MongoDB에 대화 원문을 저장하는 구조입니다."
