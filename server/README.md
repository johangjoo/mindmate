# Server

Mindmate 메모리 서버입니다. FastAPI + MongoDB로 사용자 프로필과 대화 기록을 저장합니다.

---

## 역할

음성 클라이언트가 세션을 시작하기 전에 `GET /users/{user_id}/context`로 사용자 컨텍스트를 가져오고,
대화 중 발생한 내용을 각 엔드포인트로 저장합니다.
감정 분석 결과(YHS/CJS 파트)도 이 서버에 저장됩니다.

---

## MongoDB 컬렉션

### `users`
사용자 1명당 문서 1개.

| 필드 | 타입 | 설명 |
|------|------|------|
| `user_id` | string | 고유 ID. `.env`의 `MINDMATE_USER_ID` 값과 일치 |
| `user_name` | string | 이름 |
| `age` | int \| null | 나이 |
| `birth_date` | string \| null | 생년월일 (YYYY-MM-DD) |
| `persona` | string \| null | AI 말투·성격 지시문. 세션 프롬프트에 삽입됨 |
| `robot_name` | string \| null | 로봇 호출명. 세션 프롬프트에 삽입됨 |
| `job` | string \| null | 직업 |
| `living_info` | string \| null | 거주 환경 요약 |
| `location` | string \| null | 거주 지역. 날씨 도구 기본값으로도 사용 |
| `created_at` | string | 생성 시각 (ISO 8601 UTC) |

인덱스: `user_id` unique

### `interactions`
날짜별 대화 원문. `(user_id, interaction_date)` 기준 문서 1개.

| 필드 | 타입 | 설명 |
|------|------|------|
| `user_id` | string | 사용자 ID |
| `interaction_date` | string | 날짜 (YYYY-MM-DD) |
| `conversation_text` | string | 누적 대화 원문. 문장 단위 줄바꿈(`\n`)으로 이어붙임 |

인덱스: `(user_id, interaction_date)` unique  
저장 방식: 같은 날짜로 재저장하면 기존 텍스트 뒤에 이어붙임 (append)

### `diaries`
날짜별 일기. `(user_id, diary_date)` 기준 문서 1개.

| 필드 | 타입 | 설명 |
|------|------|------|
| `user_id` | string | 사용자 ID |
| `diary_date` | string | 날짜 (YYYY-MM-DD) |
| `diary_text` | string | 누적 일기 텍스트 |

### `tasks`
날짜별 할 일. `(user_id, task_date)` 기준 문서 1개.

| 필드 | 타입 | 설명 |
|------|------|------|
| `user_id` | string | 사용자 ID |
| `task_date` | string | 날짜 (YYYY-MM-DD) |
| `task_text` | string | 누적 할 일 텍스트 |

### `emotion_analyses`
기간별 감정 분석 결과. `(user_id, period_type, period_key)` 기준 문서 1개.

| 필드 | 타입 | 설명 |
|------|------|------|
| `user_id` | string | 사용자 ID |
| `period_type` | `"day"` \| `"week"` | 집계 기간 단위 |
| `period_key` | string | 기간 키. day: `2026-04-12` / week: `2026-W15` |
| `summary` | string | 해당 기간 행동·감정 한 줄 요약 |
| `emotion_overview` | string | 감정 흐름·반복·패턴 상세 분석 |
| `actions` | string \| null | 추천 행동 목록. **week 전용**, day는 `null` |

인덱스: `(user_id, period_type, period_key)` unique  
저장 방식: 같은 키로 재저장하면 덮어씀 (upsert)

---

## 실행

```powershell
# 프로젝트 루트에서
.venv\Scripts\uvicorn server.main:app --reload

# Swagger UI
http://localhost:8000/docs
```

---

## 엔드포인트 목록

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/health` | 서버 프로세스 상태 확인 |
| GET | `/health/db` | MongoDB 연결 확인 |
| POST | `/users` | 사용자 프로필 생성 |
| POST | `/users/import-test-file` | fixtures/test_user.json으로 테스트 사용자 생성 |
| GET | `/users` | 전체 사용자 목록 조회 |
| GET | `/users/{user_id}` | 특정 사용자 조회. 클라이언트 시작 시 존재 여부 확인에도 사용 |
| POST | `/users/{user_id}/ingest-text` | 대화 원문 저장 (날짜별 append) |
| GET | `/users/{user_id}/interactions` | 대화 기록 조회 |
| POST | `/users/{user_id}/diaries` | 일기 저장 |
| GET | `/users/{user_id}/diaries` | 일기 조회 |
| POST | `/users/{user_id}/tasks` | 할 일 저장 |
| GET | `/users/{user_id}/tasks` | 할 일 조회 |
| POST | `/users/{user_id}/emotion-analyses` | 감정 분석 저장 (upsert) |
| GET | `/users/{user_id}/emotion-analyses` | 감정 분석 조회 |
| GET | `/users/{user_id}/context` | 프로필 + 최근 기록 통합 조회 |

---

## 저장 흐름

```
음성 클라이언트 (src/)
  ├── 세션 시작 전  →  GET /users/{user_id}/context  →  세션 프롬프트 생성
  └── 대화 중       →  POST /users/{user_id}/ingest-text  →  원문 누적 저장

감정 분석 파트 (YHS/CJS)
  └── 분석 완료 후  →  POST /users/{user_id}/emotion-analyses  →  결과 upsert
```

---

## 참고

- `schemas.py`: 요청·응답 Pydantic 모델. 각 필드 한국어 설명 포함
- `database.py`: MongoClient 초기화, 컬렉션 접근 함수, 인덱스 생성
- MongoDB Compass로 직접 확인: `mongodb://localhost:27017`
