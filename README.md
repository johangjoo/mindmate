# Mindmate

Mindmate는 로컬 음성 클라이언트와 MongoDB 기반 FastAPI 서버를 함께 사용하는 프로젝트입니다.

## 구성

- `src/`
  - wakeword 감지
  - 마이크 입력
  - OpenAI Realtime 연결
- `server/`
  - 사용자 정보 저장
  - 날짜별 대화 원문 저장
  - 날짜별 task 저장

## MongoDB 컬렉션

- `users`
  - 사용자 기본 정보
- `interactions`
  - `user_id + interaction_date` 기준으로 하루 원문을 `conversation_text`에 누적 저장
- `diaries`
  - `user_id + diary_date` 기준으로 하루 diary를 `diary_text`에 누적 저장
- `tasks`
  - `user_id + task_date` 기준으로 하루 task를 `task_text`에 누적 저장

## 실행

### MongoDB

```powershell
cd C:\Mindmate
docker compose -f docker-compose.mongodb.yml up -d
```

### FastAPI

```powershell
cd C:\Mindmate
C:\Mindmate\.venv\Scripts\python.exe -m uvicorn server.main:app --reload
```

### 한 번에 실행

```powershell
cd C:\Mindmate
start_mindmate.cmd
```

### Raspberry Pi 시연 설정

- `.env.example`를 `.env`로 복사
- `OPENAI_API_KEY`만 실제 값으로 채우기
- `MINDMATE_SERVER_URL`, `MINDMATE_USER_ID`는 기본값 사용 가능
- `MINDMATE_PROFILE=pi`로 실행

## 주요 API

- `POST /users`
- `POST /users/import-test-file`
- `GET /users`
- `GET /users/{user_id}`
- `POST /users/{user_id}/ingest-text`
- `GET /users/{user_id}/interactions`
- `POST /users/{user_id}/diaries`
- `GET /users/{user_id}/diaries`
- `POST /users/{user_id}/tasks`
- `GET /users/{user_id}/tasks`
- `GET /users/{user_id}/context`

## 원문 저장 예시

`POST /users/{user_id}/ingest-text`

```json
{
  "interaction_date": "2026-04-08",
  "raw_text": "오늘 저녁 7시에 엄마에게 전화해야 해. 그리고 너무 피곤해."
}
```

## Task 저장 예시

`POST /users/{user_id}/tasks`

```json
{
  "task_date": "2026-04-08",
  "task_text": "저녁 7시에 엄마에게 전화하기"
}
```

## Diary 저장 예시

`POST /users/{user_id}/diaries`

```json
{
  "diary_date": "2026-04-08",
  "diary_text": "오늘 회의가 있었고 저녁에는 집에서 쉬었다."
}
```

## 참고

- Swagger: `http://127.0.0.1:8000/docs`
- DB Health: `http://127.0.0.1:8000/health/db`
- MongoDB Compass에서 `mongodb://localhost:27017`로 직접 확인할 수 있습니다.
