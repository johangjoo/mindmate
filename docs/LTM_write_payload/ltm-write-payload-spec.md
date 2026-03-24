# LTM Write Payload Spec

## 목적

이 문서는 장기기억 후보 판정 결과와 중복/갱신 판단 결과를 결합해, 서버가 MongoDB에 바로 반영할 수 있는 최종 저장 payload 형식을 정의하기 위한 문서다.

## 1. 개요

LTM 저장 파이프라인은 아래 순서로 동작한다.

1. 사용자 발화 전사문 입력
2. 복수 장기기억 후보 판정 프롬프트 실행
3. `memory_candidates` 추출
4. 기존 장기기억 조회
5. 복수 중복/갱신 판단 프롬프트 실행
6. 두 결과를 결합해 최종 `LTM write payload` 생성
7. 서버가 payload를 보고 DB에 `insert / update / skip` 수행

즉:

- 후보 판정 결과 = 저장할 데이터 본문
- 중복/갱신 결과 = DB 반영 방식

## 2. 입력 데이터

최종 payload를 만들기 위해 필요한 입력은 아래와 같다.

- `user_id`
- `source_interaction_id`
- `memory_candidates`
- `dedup_results`

예시:

```json
{
  "user_id": "user_123",
  "source_interaction_id": "int_456",
  "memory_candidates": [
    {
      "category": "preference",
      "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
      "keywords": ["매운 음식", "음식 취향", "맵다"],
      "confidence": 0.91,
      "reason": "미래 대화에서 음식 추천에 활용 가능한 지속적 선호 정보다."
    }
  ],
  "dedup_results": [
    {
      "candidate_index": 0,
      "decision": "insert",
      "matched_memory_id": null,
      "supersedes_memory_id": null,
      "reason": "기존 기억과 중복되지 않는 새로운 선호 정보다."
    }
  ]
}
```

## 3. 최종 payload 구조

최종 payload는 `writes` 배열 형태로 정의한다.

```json
{
  "writes": [
    {
      "action": "insert | update | skip",
      "target_memory_id": "string | null",
      "document": {
        "user_id": "string",
        "source_interaction_id": "string",
        "category": "string",
        "normalized_fact": "string",
        "keywords": ["string"],
        "confidence": 0.0,
        "status": "active",
        "supersedes_memory_id": "string | null"
      },
      "reason": "string"
    }
  ]
}
```

## 4. 필드 설명

- `writes`
  - 최종 DB 반영 작업 목록
- `action`
  - `insert`, `update`, `skip` 중 하나
- `target_memory_id`
  - update 또는 duplicate 대상 기억 ID
- `document`
  - 실제 저장 또는 갱신에 사용할 장기기억 문서
- `reason`
  - 왜 해당 action이 결정되었는지 설명

## 5. action별 처리 규칙

### 5-1. insert

- 새 장기기억을 저장해야 할 때 사용
- `document`를 새 MongoDB document로 insert

예시:

```json
{
  "writes": [
    {
      "action": "insert",
      "target_memory_id": null,
      "document": {
        "user_id": "user_123",
        "source_interaction_id": "int_456",
        "category": "preference",
        "normalized_fact": "사용자는 매운 음식을 잘 못 먹는다",
        "keywords": ["매운 음식", "음식 취향", "맵다"],
        "confidence": 0.91,
        "status": "active",
        "supersedes_memory_id": null
      },
      "reason": "새로운 장기기억이므로 insert"
    }
  ]
}
```

### 5-2. update

- 기존 장기기억을 갱신해야 할 때 사용
- `target_memory_id`는 기존 기억 ID
- `document`는 새 값 기준으로 작성
- 서버는 기존 memory를 비활성화하거나 상태를 변경한 뒤 새 document를 insert할 수 있음

예시:

```json
{
  "writes": [
    {
      "action": "update",
      "target_memory_id": "mem_002",
      "document": {
        "user_id": "user_123",
        "source_interaction_id": "int_789",
        "category": "preference",
        "normalized_fact": "사용자는 반말을 선호한다",
        "keywords": ["말투", "반말"],
        "confidence": 0.88,
        "status": "active",
        "supersedes_memory_id": "mem_002"
      },
      "reason": "기존 말투 선호 기억을 최신 정보로 갱신"
    }
  ]
}
```

### 5-3. skip

- 기존 기억과 중복되어 새로 저장하지 않을 때 사용
- `document`는 `null` 처리 가능
- `target_memory_id`에는 중복으로 판단된 기존 기억 ID를 둘 수 있음

예시:

```json
{
  "writes": [
    {
      "action": "skip",
      "target_memory_id": "mem_001",
      "document": null,
      "reason": "기존 기억과 의미상 동일하여 저장 생략"
    }
  ]
}
```

## 6. 생성 규칙

각 `memory_candidates[i]`는 `dedup_results`에서 `candidate_index == i`인 결과와 매핑한다.

- `decision = insert`
  - `action = insert`
  - `document` 생성
- `decision = update`
  - `action = update`
  - `target_memory_id = matched_memory_id`
  - `document` 생성
  - `supersedes_memory_id` 반영
- `decision = duplicate`
  - `action = skip`
  - `target_memory_id = matched_memory_id`
  - `document = null`

## 7. document 최소 필드

현재 기준 최소 document 필드는 아래를 권장한다.

- `user_id`
- `source_interaction_id`
- `category`
- `normalized_fact`
- `keywords`
- `confidence`
- `status`
- `supersedes_memory_id`

추가 가능 필드:

- `memory_id`
- `embedding`
- `created_at`
- `updated_at`

이 필드들은 서버 또는 DB 레이어에서 채워도 된다.

## 8. 서버 책임

최종 payload를 실제 DB에 반영하는 책임은 서버에 있다.

서버는:

- `writes`를 순회
- `insert`면 새 document 저장
- `update`면 기존 memory 상태 변경 후 새 document 저장 또는 기존 row/document 갱신
- `skip`이면 저장 생략

즉 이 문서는 DB 조작 코드를 정의하는 것이 아니라,
DB에 반영하기 위한 최종 데이터 형식을 정의하는 문서다.

## 9. 한 줄 요약

장기기억 후보 판정 결과와 중복/갱신 판단 결과를 결합해, 서버가 MongoDB에 `insert / update / skip` 할 수 있도록 `writes[]` 형태의 최종 LTM write payload를 만든다.
