# LTM 연결 가이드

## 목적

이 문서는 현재 구현된 LTM 로직을 `YHS` 브랜치의 FastAPI 백엔드 코드에 연결하는 방법을 정리한 안내 문서다.

대상 기능은 아래와 같다.

- 장기기억 후보 판정
- 장기기억 중복/갱신 판단
- 최종 LTM write payload 생성
- MongoDB 저장소 반영
- Claude / OpenAI 호출기 연결

이 문서는 **`YHS` 브랜치에 구현된 `extract_and_store_ltm` placeholder를 실제 동작하는 LTM 파이프라인으로 교체**하는 것을 목표로 한다.

## 최근 반영 사항

연결 전 기준으로 아래 보강이 반영되어 있다.

- 후보 판정 결과와 중복/갱신 판단 결과를 최종 write payload로 합치는 서비스 구현
- 최근 사용자 발화 추출과 LTM 저장 파이프라인을 조율하는 오케스트레이터 구현
- Claude / OpenAI 공통 인터페이스 기반 LLM 호출기 구현
- 코드블록 형태 JSON 응답과 설명이 섞인 JSON 응답 파싱 보강
- MongoDB 저장소의 `insert / update / skip` 처리 구현
- 기존 기억 조회 시 `category`, `keywords`, `normalized_fact` 기준 조회 보강
- 잘못된 `candidate_index`, 중복된 판단 결과, 비정상 후보 값 검증 추가
- payload / 오케스트레이터 / LLM 호출기 / 저장소 테스트 추가 및 통과

## 전체 구조

연결 후 LTM 흐름은 아래처럼 동작한다.

1. `/chat`에서 사용자 메시지 처리
2. 응답 반환
3. 백그라운드에서 `extract_and_store_ltm(user_id, chat_history)` 실행
4. 최근 사용자 발화 추출
5. LLM으로 장기기억 후보 판정
6. MongoDB에서 기존 기억 조회
7. LLM으로 중복/갱신 판단
8. 최종 write payload 생성
9. MongoDB에 `insert / update / skip` 반영

## 가져가야 하는 파일

`YHS` 브랜치에 아래 파일들을 추가하면 된다.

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

### 4. 문서

- `docs/prompts/memory-candidate-prompt-multiple.md`
- `docs/prompts/memory-dedup-update-prompt-multiple.md`

역할:
- 후보 판정용 프롬프트
- 중복/갱신 판단용 프롬프트

### 5. 테스트

- `tests/test_ltm_write_payload_service.py`
- `tests/test_ltm_orchestrator.py`
- `tests/test_memory_llm_client.py`
- `tests/test_ltm_repository.py`

역할:
- payload 생성 검증
- 오케스트레이터 흐름 검증
- Claude/OpenAI 호출기 기본 동작 검증
- MongoDB 스타일 저장소 동작 검증

## 가져가지 않아도 되는 파일

아래 파일은 개인 참고용/로컬 테스트용이므로 `YHS` 브랜치에 올릴 필요가 없다.

- `app/examples/yhs_extract_and_store_ltm_example.py`
- `tests/manual_ltm_smoke_test.py`
- `my-role-and-next-steps.md`

## YHS 브랜치에서 실제 연결할 위치

핵심 연결 위치는 `app/main.py` 안의 `extract_and_store_ltm` 함수다.

현재 `YHS` 브랜치에는 아래 형태의 placeholder가 있다.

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

`YHS` 브랜치의 `extract_and_store_ltm`는 아래처럼 교체한다.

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

## API 키 처리 방법

현재 구현은 `memory_llm_client.py`에서 `os.getenv(...)`로 API 키를 읽는다.

즉:
- OpenAI는 `OPENAI_API_KEY`
- Claude는 `ANTHROPIC_API_KEY`
- 모델 선택은 `MEMORY_LLM_PROVIDER`

를 환경변수로 읽는다.

중요:
- 현재 코드 자체는 `.env` 파일을 직접 읽지 않는다.
- `.env`를 사용하려면 `YHS` 브랜치에서 이미 사용 중인 `load_dotenv()`가 먼저 실행되어야 한다.

### 1. 로컬 개발에서 `.env` 사용

예시:

```env
OPENAI_API_KEY=실제_OpenAI_API_키
ANTHROPIC_API_KEY=실제_Claude_API_키
MEMORY_LLM_PROVIDER=claude
MEMORY_LLM_DEBUG_RAW_RESPONSE=FALSE
```

그리고 `app/main.py` 시작 시점에 있는 `load_dotenv()`가 그대로 유지되면 `.env` 값을 읽어 환경변수처럼 사용할 수 있다.

### 2. 서버에서 직접 실행할 때

서버 환경변수로 직접 주입해도 된다.

예시:

```bash
export OPENAI_API_KEY='실제_OpenAI_API_키'
export ANTHROPIC_API_KEY='실제_Claude_API_키'
export MEMORY_LLM_PROVIDER='claude'
```

### 3. Docker / docker-compose 사용 시

앱 컨테이너에 환경변수 또는 `env_file`로 주입하면 된다.

예시:

```yaml
services:
  app:
    build: .
    env_file:
      - .env
```

### 4. 팀 프로젝트에서 주의할 점

- 실제 API 키가 들어간 `.env`는 git에 올리면 안 된다.
- 필요하면 `.env.example`만 공유한다.
- 공용 서버에서 개인 API 키를 사용할 경우 비용과 보안 책임이 개인에게 갈 수 있으니 주의한다.

## 필요한 환경변수

최소한 아래 환경변수가 필요하다.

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

원문 응답 디버깅이 필요할 때:

```env
MEMORY_LLM_DEBUG_RAW_RESPONSE=TRUE
```

이 값을 켜면 모델이 실제로 반환한 원문 응답을 그대로 출력한다.

## 프롬프트 연결 방식

`memory_llm_client.py`는 기본적으로 아래 경로의 프롬프트 문서를 읽도록 되어 있다.

- `docs/prompts/memory-candidate-prompt-multiple.md`
- `docs/prompts/memory-dedup-update-prompt-multiple.md`

프롬프트 문서를 함께 가져가면, 별도 문자열 하드코딩 없이 기본 헬퍼 함수가 자동으로 프롬프트를 읽는다.

## MongoDB 저장 방식

저장소 구현은 아래 규칙으로 동작한다.

### 1. 기존 기억 조회

- `user_id`
- `status = active`
- 후보의 `category`
- 후보의 `keywords`

를 기준으로 기존 기억 후보를 조회한다.

### 2. write action 처리

#### `insert`
- 새 document를 MongoDB에 저장

#### `update`
- 기존 memory의 `status`를 `updated`로 변경
- 새 document를 MongoDB에 저장

#### `skip`
- 저장하지 않음

## 현재 LTM document 구조

현재 구현 기준으로 장기기억 document는 아래 필드를 가진다.

- `memory_id`
- `user_id`
- `source_interaction_id`
- `category`
- `normalized_fact`
- `keywords`
- `confidence`
- `status`
- `supersedes_memory_id`
- `embedding`
- `created_at`
- `updated_at`

주의:
`YHS` 브랜치의 기존 `LongTermMemory` 모델은 `content` 중심으로 되어 있었는데, 현재 구현은 `normalized_fact` 중심이다. 따라서 `YHS` 쪽 모델도 이 구조에 맞게 정리하는 것이 좋다.

## 테스트 방법

### 1. 단위 테스트

아래 테스트 파일을 가져가서 실행한다.

```bash
python3 -m unittest \
  tests/test_ltm_write_payload_service.py \
  tests/test_ltm_orchestrator.py \
  tests/test_memory_llm_client.py \
  tests/test_ltm_repository.py
```

### 2. 수동 테스트

`tests/manual_ltm_smoke_test.py`는 개인 로컬 테스트용이므로 `YHS` 브랜치에 올릴 필요는 없다.

필요하면 해당 파일 내용을 참고해서 `YHS`에서도 같은 방식의 수동 테스트 스크립트를 별도로 만들면 된다.

## 연결 시 주의할 점

### 1. `extract_and_store_ltm` 이름 충돌

`app/main.py`에 이미 같은 이름의 함수가 있으므로, 오케스트레이터 import 시 별칭을 쓰는 것이 안전하다.

예:

```python
from app.services.ltm_orchestrator import extract_and_store_ltm as run_ltm_pipeline
```

### 2. `.env` 자동 로드 여부

현재 LLM 호출기 코드는 `os.getenv(...)`를 사용한다.
즉 `YHS` 브랜치에서 `.env`를 쓰고 있다면, 기존처럼 `load_dotenv()`가 먼저 실행되어야 한다.

### 3. 프롬프트 문서 경로 유지

기본 헬퍼는 `docs/prompts/` 경로를 기준으로 프롬프트를 읽는다.
경로를 바꾸면 `memory_llm_client.py`의 기본 경로 상수도 같이 바꿔야 한다.

### 4. 실서비스 전 추가 검토 권장

현재 구현은 MongoDB 스타일 저장소와 LTM 흐름을 기준으로 만든 초안이다.
실제 `YHS` 브랜치에 붙일 때는 아래를 추가 검토하는 것이 좋다.

- MongoDB 인덱스 전략
- `embedding` 실제 생성 방식
- 기존 기억 조회 시 검색 정확도 보강
- 에러 로깅 / 재시도 정책
- API 호출 실패 시 백그라운드 태스크 처리 방식

## 최종 연결 요약

`YHS` 브랜치에 연결하려면 아래 순서로 진행한다.

1. `app/models`, `app/services`, `app/repositories` 관련 파일 추가
2. `docs/prompts` 프롬프트 문서 추가
3. `tests` 테스트 파일 추가
4. `app/main.py`에 import 및 `build_memory_llm_client()` 추가
5. 기존 `extract_and_store_ltm` placeholder를 오케스트레이터 호출 코드로 교체
6. 환경변수(`ANTHROPIC_API_KEY` 또는 `OPENAI_API_KEY`) 설정
7. 단위 테스트 실행

한 줄로 정리하면:

**현재 브랜치에서 만든 LTM 로직은 `YHS` 브랜치의 `extract_and_store_ltm`를 오케스트레이터 기반 구현으로 교체하고, Claude/OpenAI 호출기와 MongoDB 저장소를 연결하면 바로 통합할 수 있다.**
