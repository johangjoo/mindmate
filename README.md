# 🤖 MindMate AI Backend

라즈베리파이 기반 AI 반려로봇 'MindMate'를 위한 고성능 비동기 백엔드 시스템입니다. 사용자와의 대화를 기억하고 분석하여 개인화된 상호작용을 제공하는 데 최적화되어 있습니다.

---

## 🌟 프로젝트 개요 (Overview)

MindMate 백엔드는 단순히 대화하는 AI를 넘어, **사용자의 일상을 기억하고 성장하는 동반자**를 목표로 합니다. 
FastAPI의 비동기 처리 능력과 Gemini LLM의 강력한 분석 성능을 결합하여, 실시간 대화와 심도 있는 데이터 분석을 동시에 수행합니다.

### 🎯 핵심 가치
- **Context-Aware**: 과거 대화 요약을 바탕으로 끊김 없는 맥락 유지
- **Proactive Intelligence**: 대화 중 사용자의 할 일을 스스로 추출하여 관리
- **Reliability**: 백그라운드 작업 및 재시도 로직을 통한 안정적인 서비스 제공

---

## 🛠 시스템 아키텍처

```mermaid
graph TD
    A[Raspberry Pi / Client] -->|HTTP POST /chat| B[FastAPI Server]
    B -->|Fetch Context| C[Memory Manager]
    C -->|Read/Write| D[(memory.json / MongoDB)]
    B -->|Request Response| E[Gemini LLM]
    E -->|Generate Content| B
    B -->|Response| A
    B -->|Background Task| F[Analysis Engine]
    F -->|Extract Summary & Tasks| E
    F -->|Update Memory| C
```

1. **FastAPI**: 모든 요청을 비동기로 처리하며, 대화 응답 후 무거운 분석 작업은 `BackgroundTasks`로 위임합니다.
2. **Gemini API**: 최신 `gemini-2.5-flash` 모델을 사용하여 자연스러운 대화 생성 및 비동기 대화 데이터 추출(요약, 할 일)을 담당합니다.
3. **Memory Manager**: 현재 JSON 파일 기반으로 구현되어 있으며, 향후 MongoDB로 확장 가능한 유연한 구조를 가지고 있습니다. 사용자별 프로필, 대화 원문, 요약, 추출된 할 일을 체계적으로 관리합니다.

---

## 🚀 주요 기능 및 기술 스택

### 1. 지능형 대화 및 기억 관리
- **Gemini 2.5 Flash**: 고성능 LLM을 통한 페르소나 기반 대화 생성.
- **Incremental Summarization**: 대화가 끝날 때마다 이전 맥락을 요약하여 다음 대화의 프롬프트로 활용.
- **Task Extraction**: "내일 3시에 회의 있어"와 같은 대화에서 자동으로 할 일을 추출하여 데이터베이스화.

### 2. 자동화 및 안정성
- **Daily Automated Testing**: GitHub Actions를 통해 매일 임의의 시나리오로 대화 테스트를 수행하고 결과를 레포지토리에 기록.
- **Exponential Backoff**: API 부하(503 Error) 발생 시 지수 백오프 전략을 통한 자동 재시도 로직 구현.
- **CI/CD**: 코드 변경 시 유닛 테스트 자동 수행 및 코드 무결성 검증.

---

## 🧪 테스트 및 실행

### 1. 로컬 실행
```bash
pip install -r requirements.txt
# .env 파일에 GOOGLE_API_KEY 설정 필요
uvicorn app.main:app --reload
```

### 2. 테스트 수행
```bash
# 유닛 테스트
python -m pytest tests/test_main.py

# 데일리 통합 테스트 시뮬레이션
python tests/daily_test.py
```

### 3. GitHub Actions 자동 테스트
- 매일 자정(UTC)에 자동으로 실행되도록 설정되어 있습니다.
- 결과물은 `memory.json`에 커밋되어 리포지토리에 이력이 남습니다.

---

## 📡 API Spec

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/initialize` | 사용자 프로필(이름, 나이, 직업, 페르소나) 설정 |
| POST | `/chat` | AI와 대화 수행 (맥락 자동 반영 및 백그라운드 분석) |
| GET | `/health` | 서버 상태 확인 |

---

## 📂 프로젝트 구조
- `app/`: 핵심 백엔드 로직 (FastAPI, Memory Manager)
- `data/`: 사용자 데이터 및 결과 파일 (`memory.json`, `simulation_results.json`)
- `scripts/`: 데이터 분석 및 시뮬레이션 유틸리티 스크립트
- `tests/`: 유닛 테스트 및 일일 통합 테스트 스크립트
- `.github/workflows/`: GitHub Actions 워크플로우 설정
- `Dockerfile`, `docker-compose.yml`: 컨테이너화 설정
