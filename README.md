# Mindmate

라즈베리파이 기반 AI 컴패니언 로봇 프로젝트입니다.
한국어 호출어 감지 → OpenAI Realtime API 대화 → 대화 내용 장기 기억 저장의 흐름으로 동작합니다.

---

## 전체 아키텍처

```
[라즈베리파이 로컬]                        [클라우드]
  sherpa-onnx (한국어 wakeword 감지)
  마이크 → 호출어 인식  ──감지 시──────→  OpenAI Realtime API (WebSocket)
                                            ↕  대화 중 함수 호출
                                          FastAPI 메모리 서버
                                            ↕
                                          MongoDB
```

---

## 폴더 구조

| 폴더 | 역할 |
|------|------|
| `src/` | 음성 클라이언트 런타임 (wakeword → Realtime 세션 → 오디오 I/O) |
| `server/` | FastAPI 메모리 서버 (대화 원문·일기·할 일·감정 분석 저장) |
| `settings/` | 실행 프로필 JSON (wakeword 엔진, 호출어, Realtime 지시문 등) |
| `models/` | sherpa-onnx 한국어 ASR 모델 (git 추적 제외) |
| `tools/` | 테스트·유틸리티 스크립트 |
| `docs/` | 문서 및 분석 자료 |

---

## MongoDB 컬렉션

### `users` — 사용자 프로필
| 필드 | 설명 |
|------|------|
| `user_id` | 사용자 고유 ID (`.env`의 `MINDMATE_USER_ID`와 일치) |
| `user_name` | 이름 |
| `age` | 나이 |
| `birth_date` | 생년월일 (YYYY-MM-DD) |
| `persona` | AI 말투·성격 지시문 |
| `robot_name` | 로봇 호출명 |
| `job` | 직업 |
| `living_info` | 거주 환경 |
| `location` | 거주 지역 (날씨 API 기본값) |
| `created_at` | 생성 시각 (ISO 8601 UTC) |

### `interactions` — 날짜별 대화 원문
| 필드 | 설명 |
|------|------|
| `user_id` | 사용자 ID |
| `interaction_date` | 날짜 (YYYY-MM-DD) |
| `conversation_text` | 누적 대화 원문. 문장 단위 줄바꿈(`\n`)으로 이어붙임 |

- `(user_id, interaction_date)` unique 인덱스 → 같은 날 저장 시 뒤에 이어붙임

### `diaries` — 날짜별 일기
| 필드 | 설명 |
|------|------|
| `user_id` | 사용자 ID |
| `diary_date` | 날짜 (YYYY-MM-DD) |
| `diary_text` | 누적 일기 텍스트 |

### `tasks` — 날짜별 할 일
| 필드 | 설명 |
|------|------|
| `user_id` | 사용자 ID |
| `task_date` | 날짜 (YYYY-MM-DD) |
| `task_text` | 누적 할 일 텍스트 |

### `emotion_analyses` — 기간별 감정 분석
| 필드 | 설명 |
|------|------|
| `user_id` | 사용자 ID |
| `period_type` | `"day"` 또는 `"week"` |
| `period_key` | 기간 키 (day: `2026-04-12`, week: `2026-W15`) |
| `summary` | 해당 기간 행동·감정 한 줄 요약 |
| `emotion_overview` | 감정 흐름·반복·패턴 상세 분석 |
| `actions` | 추천 행동 (week 전용, day는 `null`) |

- `(user_id, period_type, period_key)` unique 인덱스 → 재저장 시 덮어씀 (upsert)

---

## 실행

### 사전 준비

```powershell
# 1. 가상환경 생성 및 패키지 설치
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 2. sherpa-onnx 설치 (Windows cp312)
.venv\Scripts\pip install "https://files.pythonhosted.org/packages/6a/6c/4f15592dde8c32f5f17f45067c5310afb55057b26b5ae95b1345eea38f55/sherpa_onnx-1.12.28-cp312-cp312-win_amd64.whl"

# 3. 라즈베리파이 (aarch64)
pip install sherpa-onnx

# 4. 한국어 wakeword 모델 다운로드 (~126 MB)
.venv\Scripts\python tools/download_korean_model.py

# 5. .env 설정
copy .env.example .env
# OPENAI_API_KEY, MINDMATE_USER_ID, MINDMATE_SERVER_URL 입력
```

### MongoDB 실행

```powershell
docker compose -f docker-compose.mongodb.yml up -d
```

### FastAPI 서버 실행

```powershell
.venv\Scripts\uvicorn server.main:app --reload
# Swagger: http://localhost:8000/docs
```

### 음성 클라이언트 실행

```powershell
# PC
set MINDMATE_PROFILE=pc
.venv\Scripts\python src/main.py

# 라즈베리파이
MINDMATE_PROFILE=pi python src/main.py
```

### 한 번에 실행 (Windows)

```powershell
start_mindmate.cmd
```

---

## 주요 API

| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET | `/health` | 서버 상태 확인 |
| GET | `/health/db` | MongoDB 연결 확인 |
| POST | `/users` | 사용자 프로필 생성 |
| GET | `/users` | 전체 사용자 목록 |
| GET | `/users/{user_id}` | 특정 사용자 조회 |
| POST | `/users/{user_id}/ingest-text` | 대화 원문 저장 |
| GET | `/users/{user_id}/interactions` | 대화 기록 조회 |
| POST | `/users/{user_id}/diaries` | 일기 저장 |
| GET | `/users/{user_id}/diaries` | 일기 조회 |
| POST | `/users/{user_id}/tasks` | 할 일 저장 |
| GET | `/users/{user_id}/tasks` | 할 일 조회 |
| POST | `/users/{user_id}/emotion-analyses` | 감정 분석 저장 |
| GET | `/users/{user_id}/emotion-analyses` | 감정 분석 조회 |
| GET | `/users/{user_id}/context` | 프로필 + 최근 기록 통합 조회 |

> 전체 필드 설명은 Swagger(`http://localhost:8000/docs`)에서 확인하세요.

---

## Wakeword

- 엔진: **sherpa-onnx** 한국어 스트리밍 ASR (openWakeWord에서 교체)
- 별도 학습 없이 한국어 호출어 인식 가능
- 연음 변형 대응: `wake_phrases`에 여러 별칭 등록 (예: 진석, 진석아, 진서가)
- 라즈베리파이 로컬에서 항상 대기 → 서버 미연결 상태에서도 동작

```json
// settings/assistant_profile.pi.json
"wake_engine": "sherpa",
"wake_phrases": ["진석", "진석아", "진서가", ...],
"wake_model_path": "models/sherpa-onnx-streaming-zipformer-korean-2024-06-16"
```

wakeword 테스트:
```powershell
.venv\Scripts\python tools/test_sherpa_wakeword.py
.venv\Scripts\python tools/test_sherpa_wakeword.py --wakeword 진석,진석아,진서가
```

---

## 테스트 데이터

`johangjoo` 사용자로 3월 15일 ~ 4월 12일 (29일치) 샘플 대화 데이터가 삽입되어 있습니다.
- 3/15 ~ 4/5: 밝음/우울 반반 구성 (`tools/seed_interactions.py`)
- 4/6 ~ 4/12: 다양한 감정 흐름

```powershell
# 샘플 데이터 재삽입
.venv\Scripts\python tools/seed_interactions.py
```

---

## 참고

- Swagger UI: `http://localhost:8000/docs`
- DB Health: `http://localhost:8000/health/db`
- MongoDB Compass: `mongodb://localhost:27017`
