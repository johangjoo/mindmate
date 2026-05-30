# 장기기억 → Realtime 프롬프트 적재 설계

> 상태: **서버 측 Phase A 구현 완료** — `GET /users/{id}/memory-block` 라이브.
> 범위: 세션 시작 시 사용자의 누적 메모리를 어떻게 압축해 Realtime `instructions`에 끼워 넣을지.
> 섹션 구조는 OpenAI 공식 Realtime 프롬프팅 가이드의 Context 권장 패턴(Current State /
> Historical or Background Sources / Other Context)을 따른다.
> **망각(`valid_until`) 축은 이번 단계에선 적용하지 않음** — 이후 검증 통과 후 재활성화.

---

## 1. DB 테이블 (현재 상태)

| 테이블 | 계층 | 용도 | 주요 컬럼 |
|---|---|---|---|
| `users` | — | 사용자 프로필(정적 identity) | `user_id` PK, `user_name`, `persona`, `robot_name`, `job`, `location`, `habit`, `api_key`, `created_at` |
| `raw_sessions` | **L0** | 대화 원본 | `session_id` PK, `user_id`, `session_date`, `transcript` JSONB(turn 배열), `raw_text` |
| `memory_facts` | **L1** | LLM이 추출한 한 문장 사실 | `memory_id`, `user_id`, `content`, `memory_type`(preference/event/task/identity/relationship/routine/concern/knowledge), `domain_tags TEXT[]`, `importance`(1–5), `event_time`, `valid_until`(만료축, 이번 단계 미사용), `source_session_id` FK → `raw_sessions(session_id)`, `embedding VECTOR(1536)`, `created_at` |
| `reflections` | **L3** | LLM이 합성한 상위 통찰 | `reflection_id`, `user_id`, `summary`, `source_memory_ids BIGINT[]`, `embedding VECTOR(1536)`, `created_at` |
| `eval_results` | — | T1/T2/T3 실험 로그 | `test_name`, `dataset`, `question_id`, `question_type`, `correct`, `prompt_tokens`, `completion_tokens`, `latency_sec` 등 |

> **Realtime 적재에 쓰는 것은 `users` + `memory_facts` + `reflections` 세 개.**
> L0(`raw_sessions`)는 원문이라 프롬프트에 직접 넣지 않음. eval_results는 실험 전용.
> `memory_facts.user_id`/`raw_sessions.user_id`는 의도적으로 `users` FK를 걸지 않음
> (eval 하네스가 `question_id`를 `user_id`로 격리 적재할 수 있도록).

---

## 2. 전체 흐름

```
세션 시작(wake-word)
    │
    ├─ users.user_id로 프로필 조회                → ### User Profile
    │
    ├─ reflections 상위 K개(created_at DESC)      → ### Current Insights
    │
    └─ memory_facts 상위 M개 선별 후 분리
            점수:  w_imp · imp̂ + w_rec · reĉ
            (질문이 없으므로 relevance 빼고 importance + recency만)
            ※ valid_until 필터 적용 안 함 — 망각 OFF
            recency 정규값 ≥ recent_split(기본 0.5) → ### Recent Memory
            recency 정규값  < recent_split          → ### Background
    │
    ▼
[base_persona] + ## Context (### Current Insights / ### Recent Memory /
                              ### Background / ### User Profile)
    │
    ▼
Realtime session.create(instructions = 위 문자열, voice, model)
    │
    ▼
음성 세션 동안 그대로 유지(instructions는 set-once)
```

---

## 3. 압축 방식 — "추가 LLM 요약 없이 다층 선별"

매 세션 시작마다 추가 LLM 호출 **0회**(시작 지연 최소화).
대신 이미 압축된 두 레이어를 그대로 사용:

- **`memory_facts`** — `extract_facts` 단계에서 LLM이 "장기적으로 기억할 가치 있는 한 문장"으로 정제해 둔 결과.
- **`reflections`** — `reflect`가 facts 묶음에서 합성해 둔 한 문장 통찰.

즉 압축은 **(선별) + (이미 가공된 압축 산출물)** 으로 달성한다.
세션 시작 시점에 별도 요약을 다시 돌리지 않는다.

---

## 4. 점수 산식 (Generative Agents 변형, relevance 제거)

세션 시작 시점에는 "사용자 질문"이 아직 없어 코사인 relevance를 못 쓴다.
따라서 두 신호만 사용:

```text
age_days(f)     = (now - max(event_time, created_at)) 일수
recency(f)      = D ^ age_days(f)              # D = MINDMATE_RECENCY_DECAY, 기본 0.99
importance(f)   = f.importance / 5             # 1~5 → 0.2~1.0

# 후보풀(memory_facts 전체) 안에서 min-max 정규화 후 가중합
score(f) = w_REC · norm(recency) + w_IMP · norm(importance)
```

- 가중치는 `.env`의 `MINDMATE_W_RECENCY` / `MINDMATE_W_IMPORTANCE` 그대로.
- 상위 M개 fact 선택.
- `reflections`는 더 단순하게 `created_at DESC LIMIT K` (이미 합성된 결과라 추가 가중 불필요).

---

## 5. 토큰 예산 (권장)

| 블록 | 권장 개수 | 권장 토큰 |
|---|---:|---:|
| `<사용자 정보>` | — | 100–200 |
| `<종합 통찰>` (reflections) | K = 3–5 | 100–150 |
| `<누적 사실>` (memory_facts) | M = 10–15 | 300–500 |
| **합계 (메모리 블록)** | — | **≤ ~1,000** |

음성 응답 지연과 대화 컨텍스트 여유를 위해 1K 토큰 안쪽을 목표.

---

## 6. 실제 들어갈 프롬프트 예시

`build_memory_block`이 반환하는 `text`는 다음과 같은 형태(공식 Realtime 가이드의 Context
권장 구조). 클라이언트는 기존 페르소나/지시문 문자열 뒤에 그대로 append하면 됨.

```text
{base_system_instructions: 페르소나·말투 지시문}

## Context

### Current Insights
- 부상 이후 저강도 운동으로 전환하는 경향이 보임
- 학업과 운동의 균형을 잡으려고 함

### Recent Memory
- 무릎 회복 중이라 자전거 대신 수영만 한다 (출처: 2026-05-25)
- 대학교 4학년이고 졸업 준비 중이다 (출처: 2026-04-15)

### Background
- 가족과 함께 거주
- 주말마다 한강에서 자전거를 탔었다 (출처: 2026-04-10)
…

### User Profile
- 이름: 김민수
- 나이: 23
- 직업: 대학생
- 거주: 경기도 안산시
- 취미·습관: 주말 등산, 유튜브 요리 영상
- 페르소나 지시: 친한 친구처럼 반말로
```

---

## 7. 망각 OFF 처리 (이번 단계 명시)

- Realtime 적재 경로에서는 **`WHERE valid_until IS NULL OR valid_until > CURRENT_DATE` 조건을 적용하지 않는다.**
- `decide_update`로 인한 UPDATE/CONFLICT 만료가 과거에 발생했더라도, 이 경로에서는 **만료를 무시하고 전부 포함**한다.
- 결과적으로 `memory_facts` 전체 + `reflections` 전체가 후보풀.
- 망각 축은 이후 T1/T2/T3 검증의 `knowledge_update` 축 통과 후 재활성화.

---

## 8. 기존 `retrieve_ranked`와의 차이

| 항목 | 기존 `retrieve_ranked`(검색용) | Realtime 적재용(이 계획) |
|---|---|---|
| 호출 시점 | 사용자 질문 1건당 | **세션 시작 시 1회** |
| 질문 입력 | 있음(쿼리 임베딩) | 없음 |
| relevance(코사인) | 사용 | **사용 안 함** |
| recency | 사용 | 사용 |
| importance | 사용 | 사용 |
| 만료 필터(`valid_until`) | 적용 | **적용 안 함(망각 OFF)** |
| reflections | 별도 함수(`retrieve_reflections`) | **facts와 함께 한 블록에 동시 포함** |
| 출력 형태 | rows(JSON) | **한국어 프롬프트 블록 문자열** |

---

## 9. 구현 계획

### 9-1. 서버 측 — `build_memory_block`

새 함수(예: `server/memory.py` 또는 `server/realtime.py`):
```python
def build_memory_block(
    conn,
    user_id: str,
    k_reflections: int = 5,
    m_facts: int = 12,
) -> str:
    # 1) users 프로필 조회
    # 2) reflections: created_at DESC LIMIT k_reflections
    # 3) memory_facts: 후보풀 → recency/importance min-max → 가중합 → 상위 m_facts
    #    (valid_until 필터 ❌ — 망각 OFF)
    # 4) 한국어 블록 문자열로 조립해 반환
```

새 엔드포인트:
- `GET /users/{user_id}/memory-block?k_reflections=5&m_facts=12`
  → 클라이언트가 세션 시작 직전에 호출.

### 9-2. 클라이언트 측 — 음성 클라이언트 재배선

현재 `src/memory_server_client.py`는 옛 Mongo 엔드포인트(`/ingest-text`·`/context`·`/organize-now`)를 호출 — **동작 안 함**.

작업:
1. `MemoryServerClient`를 새 엔드포인트(`/sessions`, `/memory-block`, 추후 `/extract`)에 맞춰 다시 작성.
2. `src/console_session.py`에서 세션 시작 시 `/memory-block`을 호출 → 받은 문자열을 `RealtimeClientOptions.instructions`에 끼워 넣음(기존 페르소나 지시문 뒤에 append).
3. 세션 종료 시 transcript를 `POST /sessions` → 백그라운드로 `extract` 트리거(다음 작업 항목).

---

## 10. 로드맵상 위치

- 토대(Postgres+pgvector) ✅
- WRITE(추출+임베딩+적재) ✅
- READ(가중 검색) ✅
- 망각/갱신(`valid_until`, ADD/UPDATE/NOOP/CONFLICT) ✅ — *Realtime 경로에선 사용 X*
- Reflection ✅
- **Realtime 적재 서버측(Phase A)** ✅ — `GET /users/{id}/memory-block`
- 음성 클라이언트 재배선(Phase B) ⬜ — `src/memory_server_client.py`를
  새 엔드포인트로 갈아끼우고 `console_session.py`에서 세션 시작 시 주입
- 세션 종료 시 자동 추출(Phase C) ⬜
- T1/T2/T3 검증 하네스 ✅(스켈레톤) / 본격 실행 ⬜
