# MindMate Realtime App

`mindmate/realtime_app`은 OpenAI Realtime API를 이용해 텍스트 대화와 음성 테스트를 실행하는 Python 예제입니다.  
현재 구조는 MCP 없이 `function calling`만 사용하며, 모델이 요청한 도구를 로컬 Python 함수로 실행하는 방식으로 동작합니다.

## 주요 기능

- WebSocket 기반 Realtime 세션 연결
- 텍스트 입력 기반 대화 루프
- 수동 녹음 방식의 음성 테스트 클라이언트
- `function calling`을 통한 로컬 도구 실행
- Redis / MongoDB를 이용한 대화 메모리 저장 예제

## 디렉터리 구조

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

## 핵심 파일 설명

- [`main.py`](/d:/Mind/mindmate/realtime_app/main.py): 텍스트 기반 Realtime 실행 진입점
- [`realtime_client.py`](/d:/Mind/mindmate/realtime_app/realtime_client.py): WebSocket 연결, 재연결, 이벤트 수신 담당
- [`session_config.py`](/d:/Mind/mindmate/realtime_app/session_config.py): `session.update` payload 생성, 도구 등록
- [`local_tools.py`](/d:/Mind/mindmate/realtime_app/local_tools.py): 모델이 호출할 수 있는 function tool 정의와 실제 실행 함수
- [`handlers/function_call_handler.py`](/d:/Mind/mindmate/realtime_app/handlers/function_call_handler.py): 모델의 `function_call` 요청을 받아 로컬 함수를 실행하고 결과를 다시 서버로 전달
- [`handlers/response_handler.py`](/d:/Mind/mindmate/realtime_app/handlers/response_handler.py): 텍스트/오디오 응답 스트리밍 출력 처리
- [`handlers/session_handler.py`](/d:/Mind/mindmate/realtime_app/handlers/session_handler.py): 세션 생성과 갱신 이벤트 처리
- [`db/db_helper.py`](/d:/Mind/mindmate/realtime_app/db/db_helper.py): Redis / MongoDB 기반 메모리 저장 헬퍼
- [`test_realtime_voice.py`](/d:/Mind/mindmate/realtime_app/test_realtime_voice.py): 마이크 입력과 스피커 출력을 사용하는 수동 음성 테스트

## 동작 방식

텍스트 모드는 다음 순서로 동작합니다.

1. [`main.py`](/d:/Mind/mindmate/realtime_app/main.py)가 `RealtimeClient`를 생성하고 서버에 연결합니다.
2. 연결 직후 [`realtime_client.py`](/d:/Mind/mindmate/realtime_app/realtime_client.py)가 [`session_config.py`](/d:/Mind/mindmate/realtime_app/session_config.py)의 `session.update`를 전송합니다.
3. 세션에는 [`local_tools.py`](/d:/Mind/mindmate/realtime_app/local_tools.py)의 `TOOL_DEFINITIONS`가 등록됩니다.
4. 사용자가 문장을 입력하면 `conversation.item.create` 뒤에 `response.create`를 전송합니다.
5. 모델이 일반 텍스트로 답하면 [`response_handler.py`](/d:/Mind/mindmate/realtime_app/handlers/response_handler.py)가 스트리밍 출력합니다.
6. 모델이 함수 호출이 필요하다고 판단하면 `function_call`을 반환합니다.
7. [`function_call_handler.py`](/d:/Mind/mindmate/realtime_app/handlers/function_call_handler.py)가 해당 요청을 받아 [`local_tools.py`](/d:/Mind/mindmate/realtime_app/local_tools.py)의 함수를 실행합니다.
8. 함수 실행 결과를 `function_call_output`으로 다시 보내고, 이어서 `response.create`를 호출해 모델이 최종 답변을 생성하게 합니다.

## 현재 등록된 function tools

[`local_tools.py`](/d:/Mind/mindmate/realtime_app/local_tools.py)에 정의된 기본 도구는 다음과 같습니다.

- `get_sensor_data`
- `save_conversation_memory`
- `get_conversation_history`
- `get_current_time`
- `get_weather`

이 함수들은 전부 로컬 Python 코드로 실행됩니다.  
새 도구를 추가하려면 `TOOL_DEFINITIONS`에 스키마를 추가하고, 같은 이름으로 실행 함수를 등록하면 됩니다.

## 환경 변수

`realtime_app/.env` 또는 프로젝트 루트 `.env`에 아래 값을 둘 수 있습니다.

```env
OPENAI_API_KEY=your_api_key
OPENAI_REALTIME_MODEL=gpt-realtime-mini
OPENAI_VOICE=alloy

REDIS_HOST=localhost
REDIS_PORT=6379
MONGO_URI=mongodb://localhost:27017
```

추가 설정 값은 [`config.py`](/d:/Mind/mindmate/realtime_app/config.py)에서 확인할 수 있습니다.

## 설치

기본적으로 아래 패키지가 필요합니다.

```bash
pip install websocket-client python-dotenv redis pymongo
```

음성 테스트까지 사용할 경우:

```bash
pip install pyaudio
```

Windows에서 `pyaudio` 설치가 안 되면 프로젝트에 적힌 안내처럼 `pipwin` 방식이 필요할 수 있습니다.

## 실행 방법

텍스트 Realtime 클라이언트:

```bash
python -m mindmate.realtime_app.main
```

또는 `realtime_app` 폴더에서 직접 실행:

```bash
python main.py
```

음성 테스트:

```bash
python -m mindmate.realtime_app.test_realtime_voice
```

또는 `realtime_app` 폴더에서 직접 실행:

```bash
python test_realtime_voice.py
```

## 음성 테스트 사용법

- 실행 후 `Enter`를 누르면 녹음이 시작됩니다.
- 다시 `Enter`를 누르면 녹음이 끝나고 서버로 전송됩니다.
- 응답 음성은 스피커로 재생됩니다.
- 종료 명령은 `q`, `quit`, `exit`입니다.

## 주의 사항

- 텍스트 모드와 음성 모드 모두 `OPENAI_API_KEY`가 필요합니다.
- `save_conversation_memory`, `get_conversation_history` 같은 도구는 Redis / MongoDB 연결 상태에 따라 실패할 수 있습니다.
- 현재 날씨와 센서 관련 함수는 예제용 placeholder 값을 반환합니다.
- 이 앱은 현재 MCP를 사용하지 않으며, 모든 도구 호출은 `function calling`으로 처리합니다.

## 확장 포인트

- [`local_tools.py`](/d:/Mind/mindmate/realtime_app/local_tools.py)에 실제 API 연동 도구 추가
- [`db/db_helper.py`](/d:/Mind/mindmate/realtime_app/db/db_helper.py)를 프로젝트 메모리 정책에 맞게 확장
- [`main.py`](/d:/Mind/mindmate/realtime_app/main.py)에 명령어 기반 UX 추가
- [`test_realtime_voice.py`](/d:/Mind/mindmate/realtime_app/test_realtime_voice.py)에 VAD 또는 자동 재생 제어 추가
