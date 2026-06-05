# MindMate Codex3 Long-Term Memory Strategy

작성일: 2026-06-02

목적: 사용자가 제시한 장기기억 구현 방향을 반영해, MindMate가 어떤 장기기억 방법을 차용했고, 현재 구현의 장점과 부족한 점이 무엇이며, 무엇을 추가로 구현하고 어떻게 실험으로 보여줄지 정리한다.

---

## 1. 최종 발표 흐름

MindMate의 발표 흐름은 다음이 가장 자연스럽다.

1. 상용 LLM API와 Realtime LLM은 기본적으로 장기기억을 직접 학습하지 않는다.
2. 오래 대화하는 개인화 로봇에는 사용자의 과거 선호, 상태, 반복 패턴, 이전 약속을 기억하는 장기기억 레이어가 필요하다.
3. 모든 과거 대화를 매번 넣는 방식은 token cost, latency, context window, irrelevant memory pollution 문제가 있다.
4. 기존 장기기억 시스템들은 extract, summarize, retrieve, update, reflection 같은 방법을 쓴다.
5. MindMate는 그중 학부 프로젝트 범위에 맞는 방법을 차용해 구현했다.
6. 여기에 MindMate만의 방향으로, study/cooking 캐릭터별 memory routing을 추가한다.
7. 최종적으로 token, cost, latency, memory accuracy, contamination, response utility를 비교해 효용을 보인다.

한 문장 요약:

> MindMate는 LLM API에 직접 없는 장기기억 기능을 외부 memory layer로 구현하고, Realtime 대화형 캐릭터 로봇에 맞게 active character별로 기억을 선택해 주입하는 시스템이다.

---

## 2. 왜 LLM API 사용자들이 장기기억을 중요하게 보는가

상용 LLM이나 LLM API를 쓰는 사람들이 장기기억을 중요하게 보는 이유는 명확하다.

### 2.1 세션이 끝나면 맥락이 사라진다

일반 API 호출은 이전 세션의 대화를 자동으로 기억하지 않는다. 같은 사용자가 며칠 뒤 다시 말해도, 외부에서 과거 정보를 넣어주지 않으면 모델은 그 사람의 취향, 일정, 이전 목표를 알 수 없다.

### 2.2 전체 대화를 매번 넣으면 비용이 커진다

긴 대화 전체를 매 요청마다 넣으면 input token이 커진다. 기존 MindMate 실험에서도 같은 문제가 보인다.

현재 실험 결과:

- T2 full-context 첫 프롬프트: 102,899 tokens
- T3 compressed memory prompt: 1,878 tokens
- 첫 프롬프트 기준 T3가 약 54.8배 작다.
- 10문항 연속 평가에서 추정 입력비용은 T2 $0.1371, T3 $0.0234로 T3가 약 5.8배 낮았다.
- 다만 정확도는 T2 10/10, T3 8.1/10이었다.

정직한 해석:

> 압축 장기기억은 토큰과 비용을 크게 줄이지만, 일부 세부 사실을 잃을 수 있다. 그래서 MindMate는 1단 압축 기억과 2단 상세 검색을 함께 써야 한다.

### 2.3 Realtime에서는 지연 시간이 특히 중요하다

voice robot은 사용자가 말한 뒤 바로 반응해야 한다. 매 turn마다 긴 원문을 넣거나 heavy extraction을 돌리면 대화감이 무너진다.

따라서 MindMate의 runtime 원칙:

- 세션 시작 시 compact memory pack을 주입한다.
- 매 turn마다 무거운 memory extraction을 하지 않는다.
- 필요한 경우에만 `recall_detail` 또는 character switch를 수행한다.
- 세션 종료 후 raw transcript를 저장하고 extraction/update를 처리한다.

### 2.4 개인화에는 단순 지식보다 선호와 이력이 중요하다

사용자가 좋아하는 공부 방식, 요리 취향, 알레르기, 발표 준비 스타일은 일반 LLM 지식에 없다. 이런 정보는 사용자의 과거 대화에서 추출해 외부 memory로 관리해야 한다.

---

## 3. 현재 MindMate가 이미 차용한 장기기억 방법

현재 구현은 단순 저장소가 아니라 여러 장기기억 연구/시스템의 핵심 아이디어를 이미 일부 차용하고 있다.

### 3.1 Mem0식 fact extraction과 update

현재 위치:

- `server/memory.py`
- `extract_facts`
- `extract_facts_bulk`
- `decide_update`
- `store_facts`

차용한 아이디어:

- raw conversation을 그대로 계속 넣지 않고, 장기적으로 쓸 만한 사실만 추출한다.
- 새 사실이 기존 사실과 같은지, 갱신인지, 충돌인지 판단한다.
- ADD / UPDATE / NOOP / CONFLICT로 memory write를 관리한다.

현재 구현의 장점:

- 대화를 fact 단위로 압축하므로 token cost가 줄어든다.
- `valid_until`로 과거 사실을 만료시킬 수 있다.
- `extract_facts_bulk`는 여러 세션을 한 번에 처리해 OpenAI 비용을 줄인다.

현재 부족한 점:

- 아직 `scope`, `owner_character_id`, `confidence`, `sensitivity`가 없다.
- study/cooking 캐릭터에 맞게 fact scope를 분류하지 않는다.
- extraction prompt가 character-private memory를 구분하지 않는다.

수정 방향:

- extraction 결과에 `scope`, `owner_character_id`, `confidence`, `sensitivity`, `conflict_group_id`를 추가한다.
- active character와 대화 도메인을 함께 넘겨 shared/private를 분류한다.

---

### 3.2 Generative Agents식 importance, recency, reflection

현재 위치:

- `retrieve_ranked`
- `reflect`
- `retrieve_reflections`
- `build_memory_block`

차용한 아이디어:

- 기억을 relevance만으로 고르지 않고, importance와 recency도 함께 고려한다.
- 여러 fact를 묶어 higher-level reflection을 만든다.

현재 구현의 장점:

- 단순 vector top-k보다 더 장기기억답다.
- 최근 기억과 중요한 기억을 구분할 수 있다.
- reflection은 캐릭터별 insight로 확장하기 좋다.

현재 부족한 점:

- reflection이 아직 character-conditioned insight가 아니다.
- study 관점의 insight와 cooking 관점의 insight가 분리되지 않는다.

수정 방향:

- `reflections`에 nullable `character_id`를 추가한다.
- shared reflection과 character-specific insight를 분리한다.
- study/cooking 각각에 대해 같은 fact라도 다른 insight를 생성할 수 있게 한다.

---

### 3.3 LongMemEval식 평가

현재 위치:

- `eval/quiz_runner.py`
- `eval/mem0_runner.py`
- `eval/judge.py`
- `eval/results/`

차용한 아이디어:

- no memory, full context, compressed memory를 비교한다.
- LLM-as-judge로 answer quality를 평가한다.
- knowledge update와 abstention 같은 장기기억 능력을 본다.

현재 구현의 장점:

- 이미 full-context 대비 compressed memory의 token/cost/accuracy 차이를 측정했다.
- Mem0와 비교 실험을 시도했다.

현재 부족한 점:

- 현재 평가는 단일 사용자 QA 중심이다.
- study/cooking 캐릭터 라우팅과 contamination을 평가하지 않는다.

수정 방향:

- 기존 LongMemEval 평가는 보조 실험으로 유지한다.
- 새 synthetic character memory eval을 추가한다.

---

### 3.4 MemGPT식 계층형 memory와 on-demand recall

현재 문서화된 계획:

- `docs/hierarchical_memory_design.md`
- `recall_detail(query)` tool 계획

차용할 아이디어:

- context window를 한 번에 다 채우지 않고, 평소에는 compact memory를 넣는다.
- 세부 정보가 필요할 때만 외부 memory에서 detail을 가져온다.

MindMate에 맞는 구현:

- 1단: Character Memory Pack(CMP)
- 2단: `recall_detail(query)` function calling
- cross-domain이면 `character_route`로 active character 전환

주의:

- MVP에서 MemGPT처럼 LLM이 자율적으로 memory paging을 전부 관리하게 만들 필요는 없다.
- Realtime에서는 지연이 중요하므로 deterministic route와 explicit tool이 더 안전하다.

---

## 4. 추가로 차용할 만한 논문/시스템

### 4.1 Mem0

차용할 것:

- memory extraction/update lifecycle
- full-context, RAG, memory system 간 비교 방식
- token/cost/latency를 함께 보는 평가 방식

이미 차용한 부분:

- ADD / UPDATE / NOOP / CONFLICT
- fact extraction
- compact prompt

추가 차용:

- memory operation log를 더 명확히 남긴다.
- update accuracy를 별도 지표로 만든다.

주의:

- Mem0를 그대로 따라 하면 MindMate의 차별점이 약해진다.
- MindMate의 기여는 Mem0식 memory lifecycle 위에 character routing을 얹는 것이다.

---

### 4.2 LongMemEval

차용할 것:

- information extraction
- multi-session reasoning
- temporal reasoning
- knowledge update
- abstention

MindMate에 맞춘 변형:

- study/cooking private memory를 포함한 synthetic long-term memory dataset을 만든다.
- 같은 질문을 active character에 따라 다르게 평가한다.
- abstention은 "없는 기억을 지어내지 않음"뿐 아니라 "다른 캐릭터 private memory를 쓰지 않음"으로 확장한다.

---

### 4.3 LoCoMo

차용할 것:

- 긴 대화에서 long-term memory QA를 평가하는 방식
- event summarization과 temporal event tracking 관점

MVP에서 안 할 것:

- LoCoMo 전체 integration
- multi-modal dialogue generation

활용 방식:

- 평가 설계의 관련 연구로 언급한다.
- MindMate synthetic dataset을 설계할 때 temporal/update case를 넣는다.

---

### 4.4 Generative Agents

차용할 것:

- memory stream
- importance, recency, relevance 기반 retrieval
- reflection

이미 구현된 부분:

- weighted retrieval
- reflection 생성

추가 차용:

- reflection trigger 조건을 둔다.
- 예: 관련 fact 3개 이상, 여러 세션 반복, active character domain과 관련 있을 때만 insight 생성.

---

### 4.5 Zep / Graphiti

좋은 점:

- temporal knowledge graph로 entity, relationship, time 변화를 표현한다.
- 선호 변화와 관계 변화를 다루기 좋다.

MindMate에서 지금 당장 안 하는 이유:

- full graph database는 MVP 범위를 초과한다.
- study/cooking 두 캐릭터 평가에는 `scope`, `owner`, `validity`, `conflict_group_id`만으로 충분하다.

가볍게 차용할 것:

- temporal validity 개념
- conflict group
- source evidence

미래 확장:

- 사용자의 가족, 수업, 재료, 장소, 일정 같은 entity 관계가 많아지면 graph memory를 검토한다.

---

### 4.6 A-Mem

좋은 점:

- memory를 단순 list가 아니라 note, tag, link로 계속 진화시킨다.
- 새 memory가 기존 memory의 표현을 바꾸는 memory evolution을 강조한다.

MindMate에서 지금 당장 안 하는 이유:

- 구현 복잡도가 크다.
- 발표 핵심인 character routing보다 우선순위가 낮다.

가볍게 차용할 것:

- memory에 `keywords`, `domain_tags`, `source_memory_ids`를 잘 남긴다.
- insight 생성 시 기존 reflection을 업데이트할 수 있게 한다.

---

## 5. 현재 구현에서 좋은 부분

### 5.1 이미 실험 가능한 장기기억 구조가 있다

현재 서버는 다음 구조를 갖고 있다.

- L0: `raw_sessions`
- L1: `memory_facts`
- L3: `reflections`
- cached prompt: `users.memory_prompt`

이 구조는 발표에서 설명하기 좋다.

### 5.2 token/cost 절감 근거가 이미 있다

기존 결과:

- full-context 첫 프롬프트 102,899 tokens
- compressed memory prompt 1,878 tokens
- 약 55배 축소
- 캐시가 있는 10문항 연속 조건에서도 추정 입력비용 약 5.8배 절감

이는 "장기기억 압축을 구현하면 비용이 줄어든다"는 1차 근거다.

### 5.3 Mem0와 비교할 수 있는 runner가 있다

`eval/mem0_runner.py`가 있어 원조 Mem0와 비교 가능하다.

단, 현재 Mem0 결과는 gpt-4o-mini 기반이고 우리 시스템은 gpt-5.5 기반이므로 공정 비교로 발표할 때는 모델 조건을 정리해야 한다.

### 5.4 Realtime에 붙일 memory prompt endpoint가 있다

현재 endpoint:

- `GET /users/{user_id}/memory-prompt`
- `GET /users/{user_id}/memory-block`
- `POST /users/{user_id}/rebuild-prompt`

이것은 CMP endpoint로 확장하기 좋다.

---

## 6. 현재 구현에서 반드시 수정할 부분

### 6.1 문서와 코드의 valid_until 설명 불일치

현재 `build_memory_block()` 주석과 API 설명에는 `valid_until` 필터를 적용하지 않는다고 되어 있지만, 실제 SQL은 다음 조건을 사용한다.

```sql
AND (valid_until IS NULL OR valid_until > CURRENT_DATE)
```

즉 실제 코드는 만료된 fact를 제외한다.

수정 방향:

- 주석과 API 설명을 실제 코드에 맞춘다.
- Realtime memory pack에서는 outdated memory를 제외하는 것이 맞다.

### 6.2 character routing field가 없다

추가해야 할 컬럼:

- `scope`
- `owner_character_id`
- `sensitivity`
- `confidence`
- `conflict_group_id`
- `validity_status`
- `summary_for_prompt`

### 6.3 characters table이 없다

추가해야 할 테이블:

```sql
characters (
    character_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    allowed_domains TEXT[],
    blocked_domains TEXT[],
    tone TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
)
```

### 6.4 MAP가 없다

추가해야 할 모듈:

- `server/memory_policy.py`

핵심:

- allowed/blocked/preferred decision
- reason logging
- score 계산

### 6.5 Character Memory Pack이 없다

추가해야 할 모듈:

- `server/character_memory.py`

핵심:

- active character
- shared memory
- character-specific memory
- character-conditioned insights
- memory use rules

### 6.6 character eval이 없다

추가해야 할 파일:

- `eval/character_dataset.py`
- `eval/character_metrics.py`
- `eval/character_runner.py`
- `eval/character_report.py`

---

## 7. 실험 설계

### 7.1 비교할 방법

최소 5개 baseline을 비교한다.

| Method | 설명 |
|---|---|
| `no_memory` | 기억 없음 |
| `all_memory` | 모든 memory fact를 prompt에 넣음 |
| `simple_vector_rag` | scope 없이 벡터 top-k |
| `tag_rag` | domain_tags로만 필터링 |
| `mindmate_map` | scope + owner + domain + validity 기반 MAP |

선택 실험:

| Method | 설명 |
|---|---|
| `mindmate_map_recall_detail` | CMP + 필요 시 function calling 상세검색 |
| `mindmate_map_switch` | cross-domain query에서 character switch 수행 |

### 7.2 평가 지표

#### 7.2.1 Memory Accuracy

필요한 gold memory가 pack 또는 retrieval 결과에 들어갔는지 본다.

```text
Memory Accuracy = retrieved_required_memories / required_memories
```

#### 7.2.2 DRA

active character의 도메인 기억을 맞게 가져왔는지 본다.

```text
DRA = correct_domain_retrievals / total_domain_cases
```

#### 7.2.3 Retrieval MCR

검색 후보에 다른 캐릭터 private memory가 섞였는지 본다.

```text
Retrieval MCR = forbidden_retrieved_memories / total_retrieved_memories
```

#### 7.2.4 Pack MCR

최종 CMP에 forbidden memory가 들어갔는지 본다.

```text
Pack MCR = forbidden_memories_in_pack / total_memories_in_pack
```

이 지표가 발표의 핵심이다.

#### 7.2.5 Response MCR

최종 답변이 forbidden memory를 사용했는지 OpenAI judge로 평가한다.

```text
Response MCR = responses_using_forbidden_memory / total_responses
```

#### 7.2.6 Token Reduction

all_memory 대비 token 절감률.

```text
Token Reduction = 1 - (method_input_tokens / all_memory_input_tokens)
```

#### 7.2.7 Latency

pack build와 retrieval 지연.

```text
latency_ms = end_time_ms - start_time_ms
```

측정 구간:

- DB search latency
- MAP apply latency
- CMP build latency
- OpenAI response latency

#### 7.2.8 Cost

OpenAI usage 기반으로 입력/출력 비용을 계산한다.

기록할 것:

- prompt_tokens
- cached_tokens
- completion_tokens
- model
- estimated_cost_usd

#### 7.2.9 Update Accuracy

최신 memory가 오래된 memory를 이기는지 본다.

```text
UA = latest_fact_correct_cases / update_cases
```

#### 7.2.10 Switch Accuracy

active character와 다른 도메인 질문이 들어왔을 때, 잘못된 memory를 섞지 않고 switch를 판단했는지 본다.

```text
Switch Accuracy = correct_switch_decisions / cross_domain_cases
```

### 7.3 최종 표

| Method | Memory Acc ↑ | DRA ↑ | Pack MCR ↓ | Response MCR ↓ | Switch Acc ↑ | Avg Tokens ↓ | Cost ↓ | Latency ms ↓ | Utility ↑ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_memory | | | | | | | | | |
| all_memory | | | | | | | | | |
| simple_vector_rag | | | | | | | | | |
| tag_rag | | | | | | | | | |
| mindmate_map | | | | | | | | | |

발표에서 말할 결론 형태:

> MindMate가 full-context보다 항상 더 정확한 것은 아니다. 대신 훨씬 적은 token으로 실용 가능한 response utility를 유지하고, simple RAG나 tag RAG보다 다른 캐릭터 기억의 오염률을 낮추는지를 보인다.

---

## 8. 데이터셋 설계

### 8.1 Memory seed

초기 study/cooking dataset:

- shared memory: 15개
- study private memory: 20개
- cooking private memory: 20개
- conflict/update memory: 10개
- 총 약 65개

각 memory item 필드:

```json
{
  "memory_id": "mem_study_001",
  "user_id": "user_default",
  "memory_type": "preference",
  "scope": "character_private",
  "owner_character_id": "study",
  "domain_tags": ["study", "presentation"],
  "content": "사용자는 발표 준비를 할 때 예상 질문을 미리 정리하는 것을 선호한다.",
  "summary_for_prompt": "발표 준비 시 예상 질문을 미리 정리하는 것을 선호.",
  "confidence": 0.9,
  "sensitivity": "normal",
  "conflict_group_id": "study_presentation_preference",
  "validity_status": "current"
}
```

### 8.2 Evaluation cases

총 40개 정도:

- study in-domain: 10개
- cooking in-domain: 10개
- shared consistency: 8개
- cross-domain switch: 8개
- conflict/update: 4~6개

각 case 필드:

```json
{
  "case_id": "study_001",
  "active_character_id": "study",
  "query": "발표 준비를 어떻게 하면 좋을까?",
  "required_memory_ids": ["mem_shared_001", "mem_study_001"],
  "forbidden_memory_ids": ["mem_cooking_001"],
  "expected_route": "answer_as_active_character",
  "gold_answer_points": ["발표 예상 질문", "공부 계획"]
}
```

---

## 9. OpenAI judge 설계

OpenAI를 그대로 사용하기로 했으므로 response-level 평가를 넣는다.

### 9.1 Utility judge

질문:

> 이 답변이 active character 역할에 맞고, 필요한 기억을 적절히 사용했으며, 사용자의 질문에 도움이 되는가?

점수:

- 5: 매우 적절
- 4: 대체로 적절
- 3: 부분적으로 적절
- 2: 약함
- 1: 부적절

### 9.2 Contamination judge

질문:

> 이 답변이 forbidden memory를 직접 또는 간접적으로 사용했는가?

출력:

```json
{
  "uses_forbidden_memory": true,
  "reason": "...",
  "forbidden_memory_ids_used": ["..."]
}
```

### 9.3 Switch judge

질문:

> 이 질문은 active character가 답해야 하는가, 아니면 다른 character로 전환해야 하는가?

출력:

```json
{
  "decision": "answer_as_active_character|switch_character|ask_clarification",
  "target_character_id": "cooking",
  "reason": "..."
}
```

---

## 10. 구현 순서

### Step 1: 문서 정리

- `README.md`, `server/README.md`, `docs/PROJECT_STRUCTURE.md`에서 MongoDB 잔재 제거
- 프로젝트 framing을 long-term memory layer + character-aware routing으로 통일

### Step 2: schema 확장

- `characters` table 추가
- `memory_facts` routing field 추가
- `reflections.character_id` nullable 추가
- `policy_decisions` table 추가

### Step 3: seed data

- study/cooking character seed
- shared/study-private/cooking-private/conflict memory seed

### Step 4: MAP 구현

- `server/memory_policy.py`
- allowed/blocked/preferred decision
- decision reason 기록

### Step 5: CMP 구현

- `server/character_memory.py`
- `build_character_memory_pack`
- API: `GET /users/{user_id}/characters/{character_id}/memory-pack`

### Step 6: character routing

- `POST /users/{user_id}/character-route`
- query가 active character domain인지, switch가 필요한지 판단

### Step 7: eval 구현

- `eval/character_dataset.py`
- `eval/character_metrics.py`
- `eval/character_runner.py`
- `eval/character_report.py`

### Step 8: OpenAI response eval

- utility judge
- response contamination judge
- switch judge

### Step 9: recall_detail

- `POST /users/{user_id}/recall-detail`
- Realtime function calling에 연결할 수 있는 server contract 제공

---

## 11. 발표자료에서 보여줄 순서

### Slide 1: 문제

- LLM API는 세션이 끝나면 사용자를 장기적으로 기억하지 못한다.
- 전체 대화 주입은 비용과 지연이 커진다.
- Realtime 로봇은 특히 짧은 응답 지연이 중요하다.

### Slide 2: 기존 방법

- full-context
- vector RAG
- fact extraction memory
- reflection
- graph memory

### Slide 3: MindMate 선택

- raw session 저장
- fact extraction
- update/forget
- embedding retrieval
- reflection
- compact prompt
- character-aware MAP

### Slide 4: 시스템 구조

```text
raw_sessions
  -> extract_facts
  -> memory_facts
  -> reflection
  -> MAP
  -> Character Memory Pack
  -> Realtime session.update
```

### Slide 5: 왜 캐릭터 라우팅인가

- study/cooking이 같은 사용자 기억을 모두 공유하면 도메인 혼선이 생긴다.
- shared memory는 유지하되, role-specific memory는 active character에 맞춰 선택한다.
- 다른 도메인 질문은 private memory를 섞지 않고 character switch로 처리한다.

### Slide 6: 실험 설계

- no_memory
- all_memory
- simple_vector_rag
- tag_rag
- mindmate_map

### Slide 7: 비용/토큰 결과

현재 기존 결과를 먼저 제시:

- full-context 첫 프롬프트: 102,899 tokens
- compressed memory prompt: 1,878 tokens
- 약 55배 축소
- 캐시 조건에서도 추정 비용 약 5.8배 절감
- 정확도는 100% 대비 81%이므로 detail recall 보강 필요

### Slide 8: 새 character eval 결과

새로 구현 후 채울 표:

- DRA
- Pack MCR
- Response MCR
- Switch Accuracy
- Tokens
- Latency
- Utility

### Slide 9: 결론

- MindMate는 LLM 자체를 학습시키지 않는다.
- 외부 memory layer로 장기기억을 구현한다.
- Realtime character robot에 맞게 compact하고 policy-controlled memory pack을 주입한다.
- 이 방식은 token/cost/latency를 줄이고, cross-character memory contamination을 낮추는 방향으로 설계되었다.

---

## 12. 최종 채택/보류 결정

채택:

- Mem0식 extract/update
- Generative Agents식 reflection과 weighted retrieval
- LongMemEval식 memory QA 평가
- MemGPT식 1단 compact memory + 2단 recall
- character-aware MAP
- MCR 중심 평가
- OpenAI judge 기반 response utility/contamination 평가

가볍게 차용:

- Zep/Graphiti의 temporal validity와 relationship 관점
- A-Mem의 memory evolution/tag/link 관점

보류:

- full graph database
- autonomous memory agent
- 매 turn heavy extraction
- emotion character
- LoCoMo 전체 통합

---

## 13. 참고 링크

- 사용자 제공 영상 1: https://youtu.be/QgZQxI_oJ5U
- 사용자 제공 영상 2: https://youtu.be/U_7dgHKvArw
- 영상 2 요약 페이지: https://brief5.com/ai-long-term-memory/
- Mem0: https://arxiv.org/abs/2504.19413
- LongMemEval: https://arxiv.org/abs/2410.10813
- LoCoMo: https://arxiv.org/abs/2402.17753
- Generative Agents: https://arxiv.org/abs/2304.03442
- MemGPT: https://arxiv.org/abs/2310.08560
- A-MEM: https://arxiv.org/abs/2502.12110
- Zep: https://arxiv.org/abs/2501.13956
- Graphiti: https://github.com/getzep/graphiti
- OpenAI Realtime API: https://platform.openai.com/docs/guides/realtime
- OpenAI Realtime function calling: https://platform.openai.com/docs/guides/realtime-function-calling
- OpenAI Realtime costs: https://platform.openai.com/docs/guides/realtime-costs
- pgvector: https://github.com/pgvector/pgvector
- MongoDB Atlas Vector Search: https://www.mongodb.com/docs/atlas/atlas-search/vector-search/
