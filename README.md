# MindMate AI 백엔드 (MindMate AI Backend)

라즈베리파이 기반 AI 반려로봇 'MindMate'를 위한 고성능 백엔드 시스템입니다. 이 시스템은 사용자와의 대화를 기억하고 분석하여 개인화된 상호작용을 제공하는 데 최적화되어 있습니다.

## 🚀 주요 기능

### 1. 지능형 대화 기억 시스템 (Memory Management)
- **기술**: MongoDB 활용
- **기능**: 실시간 대화 맥락(단기)과 핵심 정보(장기)를 통합 관리합니다.
- **특징**: 사용자의 최근 대화 흐름을 파악하여 자연스러운 응답을 생성하고, 중요한 사용자 정보(취향, 일정 등)를 영구 저장합니다.

### 2. 비동기 대화 분석
- **기술**: FastAPI & Motor (Async MongoDB Driver)
- **기능**: LLM을 통해 대화 내용에서 핵심 요약과 할 일을 추출합니다.
- **특징**: 백그라운드 작업을 통해 대화 응답 속도에 영향을 주지 않고 기억을 생성 및 업데이트합니다.

### 3. 고성능 비동기 처리
- **기술**: FastAPI
- **기능**: 입출력(I/O) 작업을 비동기로 처리하여 다수의 사용자 요청을 지연 없이 처리합니다.

---

## 🛠 기술 스택

- **Framework**: FastAPI (Python 3.10+)
- **Database**: 
  - **MongoDB**: 대화 맥락, 사용자 프로필 및 메타데이터 저장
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
MongoDB가 로컬에 실행 중이어야 합니다.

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
pip install pytest httpx mongomock-motor

# 테스트 실행
python -m pytest tests/test_main.py
```

---

## 📡 API 엔드포인트

### 1. 사용자 초기화 (`POST /initialize`)
사용자 이름, 직업, 페르소나 등을 설정하여 대화를 시작할 준비를 합니다.

- **Request Body**:
  ```json
  {
    "name": "홍길동",
    "age": 30,
    "job": "개발자",
    "persona": "친절한 조력자"
  }
  ```

### 2. AI와 대화하기 (`POST /chat`)
사용자의 메시지를 전달하고 AI의 답변을 받습니다. 이전 대화 맥락이 자동으로 반영됩니다.

- **Request Body**:
  ```json
  {
    "message": "오늘 점심 뭐 먹을까?"
  }
  ```
- **Response**:
  ```json
  {
    "response": "AI의 답변 내용...",
    "persona": "친절한 조력자"
  }
  ```

### 3. 헬스 체크 (`GET /health`)
서버의 상태를 확인합니다.

- **Response**: `{"status": "ok"}`

---

## 📂 프로젝트 구조
- `app/main.py`: 메인 FastAPI 애플리케이션 로직
- `app/memory_manager.py`: 메모리 관리 로직 (현재 파일 기반, MongoDB 전환 예정)
- `tests/`: 유닛 테스트 코드
- `Dockerfile` & `docker-compose.yml`: 컨테이너 설정 파일
- `requirements.txt`: 파이썬 패키지 의존성 리스트

---

## 📊 데이터베이스 모니터링

Docker 컨테이너로 실행 중인 데이터베이스의 상태를 확인하는 방법입니다.

### 1. 실시간 CLI 모니터링 (터미널)

- **MongoDB**:
  ```bash
  # DB 실시간 통계 확인 (쿼리량, 메모리 등)
  docker exec -it mindmate-mongodb-1 mongostat
  # DB 쉘 직접 접속
  docker exec -it mindmate-mongodb-1 mongosh
  ```

### 2. 웹 대시보드 (Web GUI)

- **MongoDB 관리 (Mongo Express)**: [http://localhost:8081](http://localhost:8081)

### 3. 컨테이너 로그 확인

```bash
# MongoDB 엔진 로그
docker logs mindmate-mongodb-1
```
