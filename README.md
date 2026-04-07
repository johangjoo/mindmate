# mindmate

Mindmate는 로컬 음성 입력과 OpenAI Realtime 기반 대화 흐름을 실험하는 프로젝트입니다. 현재 저장소에는 두 축이 함께 있습니다.

- `src/`: wakeword, 마이크 입력, Realtime 연결을 담당하는 음성 클라이언트
- `server/`: MongoDB에 사용자 정보, 원문, 요약, 할 일을 저장하는 FastAPI 서버

## 현재 구조

음성 쪽은 `wakeword -> transcription -> Realtime` 흐름을 담당하고, 서버 쪽은 대화 메모리를 따로 저장합니다.

```text
voice client (src/)
-> transcript text
-> FastAPI server (server/)
-> MongoDB
```

MongoDB에는 아래 컬렉션을 사용합니다.

- `user_profiles`: 사용자 기본 설정
- `interactions`: 대화 원문
- `memory_summaries`: 요약된 기억
- `tasks`: 할 일

## 주요 파일

### 음성 클라이언트

- `src/main.py`: wakeword 이후 Realtime 세션 시작
- `src/config.py`: `.env` 와 프로필 로드
- `src/console_session.py`: Realtime 이벤트 처리
- `src/realtime_client.py`: OpenAI Realtime WebSocket 연결

### 저장 서버

- `server/main.py`: FastAPI 앱과 API 엔드포인트
- `server/database.py`: MongoDB 연결과 컬렉션 접근
- `server/schemas.py`: Pydantic 요청 모델
- `server/fixtures/test_user.json`: 테스트용 사용자 데이터
- `docker-compose.mongodb.yml`: MongoDB만 Docker로 실행하는 Compose 파일
- `start_mindmate.cmd`: Docker + FastAPI 동시 실행 스크립트

## 환경 변수

기본 예시는 `.env.example`에 들어 있습니다.

필수:

```env
OPENAI_API_KEY=...
OPENAI_REALTIME_MODEL=gpt-realtime-mini
MONGODB_URI=mongodb://localhost:27017
MONGODB_DB_NAME=mindmate
```

선택:

```env
OPENAI_REALTIME_INSTRUCTIONS=...
MINDMATE_PROFILE=pc
```

## 설치

```powershell
cd C:\Mindmate
python -m venv .venv
C:\Mindmate\.venv\Scripts\python.exe -m pip install --upgrade pip
C:\Mindmate\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## MongoDB 실행

Docker Desktop이 켜진 상태에서:

```powershell
cd C:\Mindmate
docker compose -f docker-compose.mongodb.yml up -d
```

종료:

```powershell
docker compose -f docker-compose.mongodb.yml down
```

## FastAPI 실행

PowerShell 실행 정책과 상관없이 `.venv` Python을 직접 쓰는 방식이 가장 안전합니다.

```powershell
cd C:\Mindmate
C:\Mindmate\.venv\Scripts\python.exe -m uvicorn server.main:app --reload
```

접속 주소:

- Swagger: `http://127.0.0.1:8000/docs`
- Health: `http://127.0.0.1:8000/health`
- DB Health: `http://127.0.0.1:8000/health/db`

## 원클릭 실행

아래 파일을 실행하면 MongoDB와 FastAPI를 순서대로 켭니다.

- `start_mindmate.cmd`

이 스크립트는:

1. Docker Engine 상태 확인
2. `docker-compose.mongodb.yml`로 MongoDB 시작
3. 새 창에서 FastAPI 실행

## 저장 서버 API

주요 엔드포인트는 아래와 같습니다.

- `POST /users`
- `POST /users/import-test-file`
- `GET /users`
- `GET /users/{user_id}`
- `POST /users/{user_id}/ingest-text`
- `GET /users/{user_id}/interactions`
- `POST /users/{user_id}/summaries`
- `GET /users/{user_id}/summaries`
- `POST /users/{user_id}/tasks`
- `GET /users/{user_id}/tasks`
- `GET /users/{user_id}/context`

### 원문 저장 테스트

1. `POST /users/import-test-file` 실행
2. 응답에서 `id` 확인
3. `POST /users/{user_id}/ingest-text` 실행

예시 body:

```json
{
  "session_id": "text-ingest-test",
  "raw_text": "오늘 저녁 7시에 엄마한테 전화해야 해. 그리고 너무 피곤해.",
  "source": "manual_text",
  "tags": ["test", "ingest"]
}
```

4. `GET /users/{user_id}/interactions` 로 저장 확인

## 음성 클라이언트 실행

기존 음성 실행 경로는 그대로 유지됩니다.

```powershell
cd C:\Mindmate
C:\Mindmate\.venv\Scripts\python.exe .\src\main.py
```

## 참고

- `PICOVOICE_ACCESS_KEY`는 현재 기본 경로에서는 필요하지 않습니다.
- `Porcupine` 관련 코드는 남아 있지만 기본 프로필은 `openWakeWord` 기준입니다.
- MongoDB 내용을 GUI로 보고 싶으면 MongoDB Compass에서 `mongodb://localhost:27017`로 접속하면 됩니다.
