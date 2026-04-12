# MindMate

이 문서는 현재 `mindmate` 프로젝트의 실제 코드 구조를 기준으로 정리한 설명 문서입니다.  
지금 프로젝트는 루트에 실행 파일과 설정 파일이 놓여 있고, `handlers/`, `db/`만 하위 폴더로 분리된 평탄한 구조를 사용합니다.

## 한 줄 요약

이 프로젝트는 OpenAI Realtime API와 대화하는 실시간 클라이언트이며, 사용자의 발화를 자동으로 원격 메모리 API 서버에 보내 저장합니다.

## 현재 디렉터리 구조

```text
mindmate/
  .env
  .gitignore
  __init__.py
  README.md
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
    remote_memory_helper.py
  handlers/
    __init__.py
    function_call_handler.py
    response_handler.py
    session_handler.py
```

## 핵심 구조

프로젝트는 크게 4개 층으로 나뉩니다.

1. 대화 실행 층
- [main.py](/d:/Mind/mindmate/main.py)
- [realtime_client.py](/d:/Mind/mindmate/realtime_client.py)

2. 이벤트 처리 층
- [event_router.py](/d:/Mind/mindmate/event_router.py)
- [state.py](/d:/Mind/mindmate/state.py)
- [handlers/session_handler.py](/d:/Mind/mindmate/handlers/session_handler.py)
- [handlers/response_handler.py](/d:/Mind/mindmate/handlers/response_handler.py)
- [handlers/function_call_handler.py](/d:/Mind/mindmate/handlers/function_call_handler.py)

3. 자동 저장 / tool 층
- [auto_persistence.py](/d:/Mind/mindmate/auto_persistence.py)
- [local_tools.py](/d:/Mind/mindmate/local_tools.py)
- [session_config.py](/d:/Mind/mindmate/session_config.py)

4. 저장소 연결 층
- [db/remote_memory_helper.py](/d:/Mind/mindmate/db/remote_memory_helper.py)

## 전체 동작 흐름

### 텍스트 입력 흐름

1. [main.py](/d:/Mind/mindmate/main.py)가 콘솔 입력을 받습니다.
2. 입력을 `conversation.item.create`로 Realtime API에 전송합니다.
3. 동시에 [auto_persistence.py](/d:/Mind/mindmate/auto_persistence.py)가 자동 저장을 예약합니다.
4. 자동 저장은 [local_tools.py](/d:/Mind/mindmate/local_tools.py)의 `ingest_text`를 호출합니다.
5. `ingest_text`는 [db/remote_memory_helper.py](/d:/Mind/mindmate/db/remote_memory_helper.py)를 통해 원격 메모리 API에 `POST /users/{user_id}/ingest-text` 요청을 보냅니다.
6. 원격 서버가 MongoDB의 `interactions` 컬렉션에 하루치 원문을 누적 저장합니다.
7. Realtime 응답은 [handlers/response_handler.py](/d:/Mind/mindmate/handlers/response_handler.py)가 콘솔에 출력합니다.

### 음성 입력 흐름

1. 사용자의 음성이 전사되면 `conversation.item.input_audio_transcription.completed` 이벤트가 들어옵니다.
2. [handlers/response_handler.py](/d:/Mind/mindmate/handlers/response_handler.py)가 전사문을 출력합니다.
3. 같은 시점에 [auto_persistence.py](/d:/Mind/mindmate/auto_persistence.py)가 자동 저장을 실행합니다.

### 모델의 tool 호출 흐름

1. 모델이 function call을 만들면 [handlers/function_call_handler.py](/d:/Mind/mindmate/handlers/function_call_handler.py)가 이를 감지합니다.
2. [local_tools.py](/d:/Mind/mindmate/local_tools.py)의 `execute(name, arguments)`가 해당 tool을 실행합니다.
3. 실행 결과는 `function_call_output`으로 다시 Realtime API에 전달됩니다.

## DB 연결 방식

현재 기본 모드는 `remote_api`입니다.

- 앱은 DB에 직접 붙지 않습니다.
- 앱은 메모리 API 서버에 JSON 요청을 보냅니다.
- 원격 서버가 MongoDB에 저장하거나 조회합니다.

즉 흐름은 아래와 같습니다.

```text
MindMate 클라이언트
-> HTTP JSON 요청
-> MEMORY_API_BASE_URL
-> FastAPI 메모리 서버
-> MongoDB
```

## 현재 등록된 tool 목록

현재 모델이 사용할 수 있는 tool은 아래 14개입니다.

### 사용자 / 메모리 관련

- `create_user_profile`
  사용자 프로필 생성

- `list_user_profiles`
  사용자 목록 조회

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
  사용자 프로필과 최근 interactions, diaries, tasks를 한 번에 조회

### 일반 유틸

- `get_sensor_data`
  예시 센서 데이터 반환

- `get_current_time`
  현재 날짜와 시간 반환

- `get_weather`
  지정 지역 현재 날씨 조회

- `get_daily_weather`
  내일 또는 주간 예보 조회

## 주요 파일 설명

### [main.py](/d:/Mind/mindmate/main.py)

- 콘솔 텍스트 입력을 받습니다.
- 입력을 Realtime API로 전송합니다.
- 응답 생성 요청을 보냅니다.
- 텍스트 입력 시 자동 저장 예약도 함께 수행합니다.

### [realtime_client.py](/d:/Mind/mindmate/realtime_client.py)

- WebSocket 연결 생성
- 세션 초기화
- 수신 이벤트를 라우터에 전달
- 재연결 처리

### [auto_persistence.py](/d:/Mind/mindmate/auto_persistence.py)

- 사용자 발화를 저장하는 자동화 로직
- 필요하면 기본 사용자 프로필을 먼저 확보
- `ingest_text`를 호출해 하루치 원문에 누적 저장

### [local_tools.py](/d:/Mind/mindmate/local_tools.py)

- 모델이 사용할 수 있는 tool 정의
- tool 설명문
- 실제 Python 함수와 tool 이름 매핑
- DB 관련 함수와 일반 유틸 함수 집합

### [db/remote_memory_helper.py](/d:/Mind/mindmate/db/remote_memory_helper.py)

- 원격 메모리 API로 HTTP 요청 전송
- 사용자 이름을 실제 `user_id`로 해석
- `users`, `interactions`, `diaries`, `tasks`, `context` 엔드포인트 호출

### [handlers/response_handler.py](/d:/Mind/mindmate/handlers/response_handler.py)

- 텍스트 응답 스트리밍 출력
- 오디오 전사 출력
- 음성 전사 완료 시 자동 저장 호출

### [handlers/function_call_handler.py](/d:/Mind/mindmate/handlers/function_call_handler.py)

- 모델이 요청한 function call 실행
- 결과를 다시 모델에게 전달

## 자동 저장 규칙

현재 자동 저장은 사용자 발화만 대상으로 합니다.

- 텍스트 입력 시 자동 저장
- 음성 전사 완료 시 자동 저장
- assistant 응답은 자동 저장하지 않음

자동 저장은 [config.py](/d:/Mind/mindmate/config.py)의 `AUTO_SAVE_USER_UTTERANCES` 설정으로 켜고 끌 수 있습니다.

## 사용자 식별 방식

사용자 식별자는 두 단계로 보일 수 있습니다.

- 앱 내부 기본 사용자 키
  - 예: `user_005`
- 서버가 실제로 저장하는 사용자 ID
  - 예: Mongo ObjectId 문자열

앱은 기본 사용자 키를 사용해 저장을 시도할 수 있고, [db/remote_memory_helper.py](/d:/Mind/mindmate/db/remote_memory_helper.py)가 사용자 목록을 조회해 실제 `user_id`로 바꾼 뒤 원격 서버에 요청을 보냅니다.

## 환경 변수

[config.py](/d:/Mind/mindmate/config.py)가 `.env`를 읽습니다.

### 필수

- `OPENAI_API_KEY`

### 자주 쓰는 설정

- `OPENAI_REALTIME_MODEL`
  기본값: `gpt-realtime-mini`

- `OPENAI_VOICE`
  기본값: `alloy`

- `ROBOT_NAME`
  기본값: `MindMate`

- `DEFAULT_USER_ID`
  자동 저장 시 기본으로 쓸 사용자 키

- `MEMORY_API_BASE_URL`
  원격 메모리 API 주소

- `MEMORY_API_TIMEOUT_SECONDS`
  원격 요청 타임아웃

- `AUTO_SAVE_USER_UTTERANCES`
  사용자 발화 자동 저장 여부

- `DEFAULT_WEATHER_LOCATION`
  위치 없는 날씨 질문의 기본 지역

## 실행 방법

프로젝트 루트에서 직접 실행:

```bash
python main.py
```

패키지 실행:

```bash
python -m mindmate.main
```

## 저장 확인 방법

원격 API 모드에서는 Swagger로 확인하는 것이 가장 쉽습니다.

1. `GET /users`
   저장된 사용자와 실제 `user_id` 확인

2. `GET /users/{user_id}/interactions`
   저장된 대화 원문 확인

3. `GET /users/{user_id}/context`
   사용자 정보와 최근 interactions, diaries, tasks를 한 번에 확인

## 발표용 요약

이 프로젝트는 실시간 대화를 처리하는 클라이언트와 메모리 저장 서버가 분리된 구조입니다.

- 클라이언트는 OpenAI Realtime API와 대화합니다.
- 사용자가 말하면 발화를 자동으로 저장합니다.
- 저장은 앱이 DB에 직접 쓰는 게 아니라, 원격 메모리 API에 JSON 요청을 보내는 방식입니다.
- 원격 서버가 MongoDB에 실제 저장을 담당합니다.
