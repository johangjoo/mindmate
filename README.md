# MindMate

MindMate는 OpenAI Realtime API와 로컬 도구를 연결해 대화, 메모리 저장, 날씨 조회, 구글 캘린더 일정 관리를 처리하는 콘솔 기반 어시스턴트입니다.

## 핵심 기능

- OpenAI Realtime API를 통한 실시간 텍스트/오디오 응답
- 요리사 캐릭터와 학습도우미 캐릭터 에이전트 전환
- 사용자 발화 자동 저장
- 메모리 API를 통한 프로필, 원본 세션, 장기 기억 관리
- 구글 캘린더 일정 생성, 조회, 수정, 삭제
- 현재 날씨와 예보 조회

## 디렉터리 구조

```text
mindmate/
  .env
  .gitignore
  README.md
  __init__.py
  auto_persistence.py
  config.py
  event_router.py
  google_calendar_helper.py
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
  venv/
```

## 실행 흐름

### 1. 앱 시작

- `main.py`가 콘솔 입력 루프를 시작합니다.
- 실행 옵션이나 환경 변수로 사용할 캐릭터 에이전트를 선택합니다.
- `RealtimeClient`가 OpenAI Realtime API와 WebSocket 연결을 맺습니다.
- 연결 직후 `session.update`를 보내 모델 지침과 tool 목록을 등록합니다.

### 2. 사용자 입력 처리

- 사용자가 텍스트를 입력하면 `conversation.item.create` 이벤트로 서버에 전송합니다.
- 같은 입력은 `auto_persistence.py`를 통해 백그라운드에서 단일 turn 세션으로 저장합니다.
- 이어서 `response.create`를 보내 모델 응답 생성을 요청합니다.
- 콘솔 세션이 끝나면 전체 원문을 `/users/{user_id}/sessions`에 저장하고 `/users/{user_id}/sessions/{session_id}/extract`로 장기 기억 추출을 요청합니다.

### 3. 모델 응답 처리

- 텍스트 응답은 `handlers/response_handler.py`가 스트리밍 출력합니다.
- 오디오 전사 이벤트도 같은 핸들러에서 누적하고 출력합니다.
- 응답 안에 function call이 있으면 `handlers/function_call_handler.py`가 로컬 tool을 실행합니다.

### 4. 로컬 tool 실행

- `local_tools.py`가 모델이 호출할 수 있는 모든 tool 정의와 실제 Python 함수 매핑을 가지고 있습니다.
- 캘린더 관련 작업은 `google_calendar_helper.py`를 통해 Google Calendar API로 전달됩니다.
- 메모리 관련 작업은 `db/remote_memory_helper.py`를 통해 외부 메모리 API 서버로 전달됩니다.

## 주요 파일 설명

### `main.py`

- 콘솔 입력을 받습니다.
- 사용자 입력을 Realtime API로 보냅니다.
- 자동 저장을 예약합니다.
- 응답 완료 전까지 간단한 대기 루프를 관리합니다.

### `realtime_client.py`

- WebSocket 연결 생성과 종료를 담당합니다.
- `session.update`를 전송합니다.
- 서버 이벤트를 라우터에 전달합니다.
- 연결이 끊기면 재연결을 시도합니다.

### `session_config.py`

- Realtime 세션에 보낼 모델 지침을 정의합니다.
- 요리사 캐릭터와 학습도우미 캐릭터의 지침을 분리해 관리합니다.
- 선택한 캐릭터에 맞는 장기 기억을 검색해 세션 시작 맥락에 포함합니다.
- 현재 등록된 tool 목록을 세션에 포함합니다.

### `event_router.py`

- 이벤트 타입별 핸들러를 등록하고 호출합니다.

### `state.py`

- 연결 상태, 응답 상태, 누적 텍스트, 오디오 버퍼 등을 저장합니다.
- 공용 `send_event()` 함수를 제공합니다.

### `auto_persistence.py`

- 사용자 발화를 자동 저장합니다.
- 세션 종료 시 원본 세션 저장과 장기 기억 추출을 요청합니다.
- 사용자 프로필은 자동 생성하지 않고 `.env`의 `MINDMATE_USER_ID`, `MINDMATE_API_KEY`가 맞는지 확인합니다.

### `local_tools.py`

- 모델이 사용할 수 있는 tool 정의를 담고 있습니다.
- tool 이름과 실제 Python 함수를 연결합니다.
- 메모리, 캘린더, 날씨, 센서, 시간 관련 기능을 제공합니다.

### `google_calendar_helper.py`

- 구글 OAuth 인증을 처리합니다.
- 액세스 토큰과 리프레시 토큰을 로컬 파일에 저장합니다.
- 일정 생성, 조회, 수정, 삭제를 담당합니다.
- 타임존이 없는 입력도 `Asia/Seoul` 기준 ISO 8601 형태로 정규화합니다.

### `db/remote_memory_helper.py`

- 외부 메모리 API 서버와 HTTP로 통신합니다.
- 사용자 프로필, 원본 세션, 장기 기억, 메모리 블록 조회/저장을 담당합니다.

## 현재 등록된 tool 목록

현재 모델이 사용할 수 있는 tool은 총 `14개`입니다.

### 메모리/사용자 관련

- `get_user_profile`
- `search_memory_facts`
- `list_memory_facts`
- `get_memory_block`
- `create_memory_note`
- `create_task`

프로필 생성, 예전 대화/일기/할 일 조회 함수, 감정 분석 조회/저장 함수는 내부 호환용으로 남아 있지만 세션 tool 목록에는 노출하지 않습니다.

### 구글 캘린더 관련

- `create_calendar_event`
- `list_calendar_events`
- `update_calendar_event`
- `delete_calendar_event`

### 일반 도구

- `get_current_time`
- `get_weather`
- `get_daily_weather`

## 구글 캘린더 연동

구글 캘린더 기능은 다음 파일과 환경 변수에 의존합니다.

### 필요한 파일

- `credentials.json`
  - 구글 클라우드에서 발급한 OAuth 클라이언트 정보
- `google_calendar_token.json`
  - 첫 로그인 후 생성되는 사용자 토큰 파일

이 파일들은 민감 정보이므로 `.gitignore`에 포함되어 있으며 저장소에 올리면 안 됩니다.

### 관련 환경 변수

- `GOOGLE_CALENDAR_CREDENTIALS_PATH`
- `GOOGLE_CALENDAR_TOKEN_PATH`
- `GOOGLE_CALENDAR_ID`
- `GOOGLE_CALENDAR_TIMEZONE`
- `GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES`

기본값은 `config.py`에 정의되어 있고, 별도 지정이 없으면 프로젝트 내부 파일 경로와 `Asia/Seoul` 타임존을 사용합니다.

## 환경 변수

### 필수

- `OPENAI_API_KEY`

### 자주 사용하는 값

- `OPENAI_REALTIME_MODEL`
- `OPENAI_VOICE`
- `ROBOT_NAME`
- `MINDMATE_AGENT_MODE`
- `MINDMATE_SERVER_URL`
- `MINDMATE_USER_ID`
- `MINDMATE_API_KEY`
- `MEMORY_API_TIMEOUT_SECONDS`
- `AUTO_SAVE_USER_UTTERANCES`
- `AUTO_ORGANIZE_SESSION_ON_EXIT`
- `DEFAULT_WEATHER_LOCATION`

## 실행 방법

### 가상환경 활성화

PowerShell 기준:

```powershell
cd d:\Mind\mindmate
.\venv\Scripts\Activate.ps1
```

### 직접 실행

```powershell
python main.py
```

### 캐릭터 선택 실행

```powershell
python main.py --agent chef
python main.py --agent study
```

환경 변수로 기본 캐릭터를 고정할 수도 있습니다.

```powershell
$env:MINDMATE_AGENT_MODE="chef"
python main.py
```

### 모듈 실행

```powershell
python -m mindmate.main
```

## 동작 확인 팁

### 메모리 API 확인

- `GET /users`
- `GET /users/{user_id}`
- `POST /users/{user_id}/sessions`
- `GET /users/{user_id}/facts`
- `GET /users/{user_id}/facts/search`
- `GET /users/{user_id}/memory-block`

### 구글 캘린더 확인

- 일정 생성 후 `html_link`가 반환되는지 확인
- 일정 조회 시 날짜 범위를 ISO 8601 형식으로 넘기는지 확인
- 일정 수정/삭제 전에는 먼저 `list_calendar_events`로 대상 이벤트를 찾는 흐름을 권장

## 주의 사항

- `.env`, `credentials.json`, `google_calendar_token.json`은 저장소에 올리지 않도록 유지해야 합니다.
- 구글 캘린더 시간 입력은 가능한 한 ISO 8601 형식으로 전달하는 것이 안전합니다.
- Realtime 세션 지침이 바뀌었으면 앱을 재시작해야 새 설정이 반영됩니다.
