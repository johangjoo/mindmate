# LTM 연결 가이드

## 목차

1. 목적
2. 폴더별 용도 설명
3. 가져가야 하는 파일
4. 실제 연결할 위치
5. `app/main.py`에서 해야 할 일
6. 환경변수 설정
7. 최종 연결 요약

## 목적

이 문서는 현재 구현된 LTM 로직을 FastAPI 기반 백엔드 개발 파트 코드에 연결하는 방법을 정리한 안내 문서다.

이 문서는 **백엔드 개발 파트에 구현된 `extract_and_store_ltm` placeholder를 실제 동작하는 LTM 파이프라인으로 교체**하는 것을 목표로 한다.

## 폴더별 용도 설명

연결 전에 각 폴더가 어떤 책임을 가지는지 먼저 이해하면 파일 목록을 보기 쉽다.

### 1. `app/models`

장기기억 후보 판정 결과, 중복/갱신 판단 결과, 최종 저장 문서 형태처럼 **LTM 파이프라인에서 공통으로 쓰는 데이터 구조**를 정의하는 폴더다.

### 2. `app/services`

후보 판정 결과와 중복/갱신 결과를 조합하고, LLM을 호출하고, 전체 LTM 흐름을 순서대로 실행하는 **비즈니스 로직 계층**이다.

### 3. `app/repositories`

MongoDB에서 기존 기억을 조회하고, 최종 write payload를 실제 `insert / update / skip` 작업으로 반영하는 **저장소 접근 계층**이다.

### 4. `docs/prompts`

장기기억 후보 판정과 중복/갱신 판단에 사용하는 **LLM 프롬프트 문서**가 들어 있는 폴더다.

### 5. `tests`

payload 생성, 오케스트레이터 흐름, LLM 호출기, 저장소 동작이 의도대로 동작하는지 검증하는 **정식 테스트 코드**가 들어 있는 폴더다.

### 파일 계층 구조

```text
app/
├── models/
│   ├── __init__.py
│   └── ltm.py
├── repositories/
│   ├── __init__.py
│   └── ltm_repository.py
└── services/
    ├── __init__.py
    ├── ltm_orchestrator.py
    ├── ltm_write_payload_service.py
    └── memory_llm_client.py

docs/
└── prompts/
    ├── memory-candidate-prompt-multiple.md
    └── memory-dedup-update-prompt-multiple.md

tests/
├── test_ltm_orchestrator.py
├── test_ltm_repository.py
├── test_ltm_write_payload_service.py
└── test_memory_llm_client.py
```

## 가져가야 하는 파일

백엔드 개발 파트에 아래 파일들을 추가하면 된다.

### 1. 모델

- `app/models/__init__.py`
- `app/models/ltm.py`

역할:
- 후보 판정 결과 구조
- 중복/갱신 결과 구조
- MongoDB에 저장할 LTM document 구조
- 최종 write action 구조 정의

### 2. 서비스

- `app/services/__init__.py`
- `app/services/ltm_write_payload_service.py`
- `app/services/ltm_orchestrator.py`
- `app/services/memory_llm_client.py`

역할:
- 후보 판정 결과 + 중복/갱신 결과를 최종 write payload로 변환
- 전체 LTM 파이프라인 오케스트레이션
- Claude / OpenAI API 호출
- 프롬프트 파일 로딩

### 3. 저장소

- `app/repositories/__init__.py`
- `app/repositories/ltm_repository.py`

역할:
- 기존 LTM 조회
- MongoDB에 `insert / update / skip` 반영

### 4. 프롬프트

- `docs/prompts/memory-candidate-prompt-multiple.md`
- `docs/prompts/memory-dedup-update-prompt-multiple.md`

## 실제 연결할 위치

핵심 연결 위치는 `app/main.py` 안의 `extract_and_store_ltm` 함수다.

현재 백엔드 개발 파트에는 아래 형태의 placeholder가 있다.

```python
async def extract_and_store_ltm(user_id: str, chat_history: List[str]):
    pass
```

이 함수를 오케스트레이터 기반 로직으로 교체하면 된다.

## app/main.py에서 해야 할 일

### 1. import 추가

`app/main.py`에 아래 import를 추가한다.

```python
import os
import uuid

from app.repositories.ltm_repository import MongoLTMRepository
from app.services.ltm_orchestrator import extract_and_store_ltm as run_ltm_pipeline
from app.services.memory_llm_client import (
    build_default_claude_memory_llm_client,
    build_default_openai_memory_llm_client,
)
```

주의:
- 이름 충돌을 피하려고 오케스트레이터의 `extract_and_store_ltm`는 `run_ltm_pipeline` 같은 별칭으로 import하는 것이 좋다.

### 2. LLM 호출기 선택 함수 추가

`app/main.py` 또는 별도 설정 파일에 아래 함수를 추가한다.

```python
def build_memory_llm_client():
    provider = os.getenv("MEMORY_LLM_PROVIDER", "claude").strip().lower()

    if provider == "claude":
        return build_default_claude_memory_llm_client()

    if provider == "openai":
        return build_default_openai_memory_llm_client()

    raise ValueError(f"지원하지 않는 LLM provider입니다: {provider}")
```

### 3. 기존 placeholder 함수 교체

`extract_and_store_ltm`는 아래처럼 교체한다.

```python
async def extract_and_store_ltm(user_id: str, chat_history: list[str]):
    llm_client = build_memory_llm_client()
    ltm_repository = MongoLTMRepository(db.memories)

    source_interaction_id = str(uuid.uuid4())

    return await run_ltm_pipeline(
        user_id=user_id,
        source_interaction_id=source_interaction_id,
        chat_history=chat_history,
        memory_candidate_extractor=llm_client.generate_memory_candidates,
        memory_dedup_evaluator=llm_client.evaluate_memory_dedup,
        ltm_repository=ltm_repository,
    )
```

이렇게 하면 현재 `/chat`에서 background task로 넘기는 `extract_and_store_ltm`가 실제 LTM 파이프라인을 수행하게 된다.

## 환경변수 설정

현재 구현은 `memory_llm_client.py`에서 `os.getenv(...)`로 값을 읽는다. 따라서 아래 환경변수를 실행 환경에 넣어야 한다.

### Claude 사용 시

```env
ANTHROPIC_API_KEY=실제_클로드_API_키
MEMORY_LLM_PROVIDER=claude
```

### OpenAI 사용 시

```env
OPENAI_API_KEY=실제_OpenAI_API_키
MEMORY_LLM_PROVIDER=openai
```

### 선택 옵션

원문 응답 디버깅이 필요하면 아래 값을 추가한다.

```env
MEMORY_LLM_DEBUG_RAW_RESPONSE=TRUE
```

`.env` 파일을 사용할 경우에는 `load_dotenv()`가 먼저 실행되어야 한다.

## 최종 연결 요약

백엔드 개발 파트에 연결하려면 아래 순서로 진행한다.

1. `app/models`, `app/services`, `app/repositories` 관련 파일 추가
2. `docs/prompts` 프롬프트 문서 추가
3. `app/main.py`에 import 및 `build_memory_llm_client()` 추가
4. 기존 `extract_and_store_ltm` placeholder를 오케스트레이터 호출 코드로 교체
5. 환경변수(`ANTHROPIC_API_KEY` 또는 `OPENAI_API_KEY`) 설정

한 줄로 정리하면:

**현재 LTM 로직은 백엔드 개발 파트의 `extract_and_store_ltm`를 오케스트레이터 기반 구현으로 교체하고, Claude/OpenAI 호출기와 MongoDB 저장소를 연결하면 바로 통합할 수 있다.**
