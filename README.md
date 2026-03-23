# MindMate AI 백엔드 (MindMate AI Backend)

라즈베리파이 기반 AI 반려로봇 'MindMate'를 위한 고성능 백엔드 시스템입니다. 이 시스템은 사용자와의 대화를 기억하고 분석하여 개인화된 상호작용을 제공하는 데 최적화되어 있습니다.

## 🚀 주요 기능

### 1. 단기기억 (Short-Term Memory, STM)
- **기술**: Redis 활용
- **기능**: 최근 10개의 대화 쌍(User & AI)을 유지하여 대화의 맥락을 파악합니다.
- **특징**: 1시간 동안 활동이 없으면 자동으로 메모리가 정리되어 효율적인 자원 관리를 수행합니다.

### 2. 장기기억 (Long-Term Memory, LTM)
- **기술**: MongoDB & 벡터 검색(준비 중)
- **기능**: 대화 내용에서 핵심 정보(사용자 취향, 일정, 프로필 등)를 추출하여 저장합니다.
- **특징**: 비동기 백그라운드 작업을 통해 대화 응답 속도에 영향을 주지 않고 기억을 생성합니다.

### 3. 고성능 비동기 처리
- **기술**: FastAPI & Motor (Async MongoDB Driver)
- **기능**: 입출력(I/O) 작업을 비동기로 처리하여 다수의 사용자 요청을 지연 없이 처리합니다.

---

## 🛠 기술 스택

- **Framework**: FastAPI (Python 3.10+)
- **Database**: 
  - **Redis**: 실시간 단기 맥락 유지
  - **MongoDB**: 장기 데이터 및 메타데이터 저장
- **Infra**: Docker & Docker Compose (컨테이너화 지원)
- **Testing**: Pytest, Mocking

---

## 💻 실행 방법

### 1. Docker를 이용한 실행 (권장)
Docker 및 Docker Compose가 설치되어 있어야 합니다.

```bash
# 컨테이너 빌드 및 실행
docker-compose up --build -d

# 실행 확인 (Health Check)
curl http://localhost:8000/health
```

### 2. 로컬 개발 환경에서 실행
Redis와 MongoDB가 로컬에 실행 중이어야 합니다.

```bash
# 가상 환경 생성 및 활성화
python -m venv venv
source venv/bin/activate  # Windows: .\venv\Scripts\activate

# 의존성 설치
pip install -r requirements.txt

# 서버 실행
uvicorn app.main:app --reload
```

---

## 🧪 테스트 실행

작성된 유닛 테스트를 통해 시스템의 정상 작동 여부를 확인할 수 있습니다.

```bash
# 의존성 설치 (테스트용 포함)
pip install pytest httpx fakeredis mongomock-motor

# 테스트 실행
python -m pytest tests/test_main.py
```

---

## 📡 API 엔드포인트

### 1. AI와 대화하기 (`POST /chat`)
사용자의 메시지를 전달하고 AI의 답변과 현재 맥락 상태를 반환받습니다.

- **Request Body**:
  ```json
  {
    "user_id": "unique_user_id",
    "message": "오늘 점심 뭐 먹을까?"
  }
  ```
- **Response**:
  ```json
  {
    "user_id": "unique_user_id",
    "response": "AI의 답변 내용...",
    "context_count": 5
  }
  ```

### 2. 헬스 체크 (`GET /health`)
서버의 상태를 확인합니다.

- **Response**: `{"status": "ok"}`

---

## 📂 프로젝트 구조
- `app/main.py`: 메인 FastAPI 애플리케이션 로직
- `tests/`: 유닛 테스트 코드
- `Dockerfile` & `docker-compose.yml`: 컨테이너 설정 파일
- `requirements.txt`: 파이썬 패키지 의존성 리스트

---

## 📊 데이터베이스 모니터링

Docker 컨테이너로 실행 중인 데이터베이스의 상태를 확인하는 방법입니다.

### 1. 실시간 CLI 모니터링 (터미널)

- **Redis (단기기억)**:
  ```bash
  # 실시간 유입되는 명령어 모니터링
  docker exec -it mindmate-redis-1 redis-cli monitor
  # 현재 저장된 모든 키 확인
  docker exec -it mindmate-redis-1 redis-cli keys *
  ```
- **MongoDB (장기기억)**:
  ```bash
  # DB 실시간 통계 확인 (쿼리량, 메모리 등)
  docker exec -it mindmate-mongodb-1 mongostat
  # DB 쉘 직접 접속
  docker exec -it mindmate-mongodb-1 mongosh
  ```

### 2. 웹 대시보드 (Web GUI)

별도의 설치 없이 브라우저에서 바로 DB 상태를 모니터링하고 데이터를 조작할 수 있습니다.

- **MongoDB 관리 (Mongo Express)**: [http://localhost:8081](http://localhost:8081)
- **Redis 관리 (Redis Commander)**: [http://localhost:8082](http://localhost:8082)

### 3. 로컬 전용 GUI 도구 (전문가용)

### 3. 컨테이너 로그 확인

```bash
# Redis 에러 및 이벤트 로그
docker logs mindmate-redis-1
# MongoDB 엔진 로그
docker logs mindmate-mongodb-1
```
