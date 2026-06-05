# MindMate Codex Working Note

작성일: 2026-06-02

이 문서는 Codex와 Claude Code가 같은 방향으로 논의하기 위한 작업 기준이다. 핵심 목적은 MindMate를 과장된 "새 모델"이 아니라, 실제 구현 가능한 학부 프로젝트로 방어 가능한 **Realtime LLM companion robot용 character-aware long-term memory routing layer**로 정렬하는 것이다.

---

## 1. 고정할 프로젝트 주장

MindMate의 최종 주장은 다음으로 고정한다.

> MindMate is a character-aware long-term memory routing layer for a Realtime LLM companion robot.

말하면 안 되는 주장:

- MindMate는 새 MoE 모델이다.
- MindMate는 LLM을 학습시킨다.
- LLM 자체가 사용자를 장기적으로 기억한다.
- 단순 RAG보다 모든 면에서 항상 우월하다.

말해야 하는 주장:

- API 기반 Realtime LLM은 런타임에 가중치를 업데이트하지 못한다.
- 따라서 장기기억은 외부 DB와 retrieval/prompt/session.update/tool call로 구현한다.
- MindMate의 기여는 추출 알고리즘 자체가 아니라, **단일 사용자와 여러 AI 캐릭터 사이에서 공유 기억과 캐릭터별 비공개 기억을 라우팅하고 오염을 측정하는 정책과 평가 프로토콜**이다.

---

## 2. 현재 레포 상태 진단

현재 `C:\Mindmate`는 브리프의 초기 MongoDB 구조와 달리 이미 **FastAPI + PostgreSQL + pgvector** 기반으로 많이 구현되어 있다.

이미 강한 부분:

- `server/`에 장기기억 서버가 있다.
- `server/schema.sql`에 `users`, `raw_sessions`, `memory_facts`, `reflections`, `eval_results`가 있다.
- `server/memory.py`에 fact extraction, embedding, ADD/UPDATE/NOOP/CONFLICT, reflection, prompt build, weighted retrieval이 있다.
- `eval/`에 LongMemEval 기반 T1/T2/T3 비교와 Mem0 비교 흔적이 있다.
- `CLAUDE.md`, `HANDOFF.md`는 현재 Postgres 방향을 비교적 정확히 설명한다.

위험한 부분:

- 루트 `README.md`, `server/README.md`, 일부 `src` 문서는 아직 MongoDB 기준으로 남아 있다.
- `src/memory_server_client.py`가 제거된 옛 엔드포인트(`/context`, `/organize-now`, `/ingest-text`)를 호출한다.
- 현재 메모리 스키마에는 `scope`, `owner_character_id`, `sensitivity`, `confidence`, `conflict_group_id` 같은 캐릭터 라우팅 핵심 필드가 없다.
- 현재 `build_memory_block()`은 사용자 단위 압축 프롬프트이며, active character별 `Character Memory Pack`이 아니다.
- 현재 평가 harness는 장기기억 QA 중심이고, 브리프가 요구하는 `Memory Contamination Rate`를 직접 검증하지 않는다.

결론:

> 이미 완성도가 높은 Postgres/pgvector 기반 장기기억 서버를 버리고 MongoDB로 되돌릴 이유는 약하다. 단, 브리프와 교수/발표 요구가 MongoDB를 명시적으로 강제한다면 논의가 필요하다. 현 시점의 합리적 방향은 Postgres 구현을 유지하고, 그 위에 character-aware MAP/CMP/eval을 추가하는 것이다.

---

## 3. 정당성을 확보하려면 고쳐야 할 것

### 3.1 문서 정합성

우선 문서가 현재 구현과 같은 말을 해야 한다.

수정 대상:

- `README.md`
- `server/README.md`
- `docs/PROJECT_STRUCTURE.md`
- `src/README.md`
- 필요하면 `CLAUDE.md`, `HANDOFF.md`

수정 방향:

- MongoDB 설명을 PostgreSQL/pgvector 설명으로 교체한다.
- 프로젝트 설명을 "character-aware memory routing layer"로 바꾼다.
- "모델이 기억한다", "새 MoE" 같은 위험한 표현을 제거한다.
- Realtime session은 단기 상태이고 장기기억은 외부 DB가 담당한다는 점을 명시한다.

정당성:

- 문서가 구현과 다르면 발표/심사에서 신뢰가 떨어진다.
- 기존 `README.md`가 MongoDB를 말하는 동안 실제 서버는 Postgres이므로, 현재 상태는 방어하기 어렵다.

### 3.2 메모리 스키마 확장

`memory_facts`를 캐릭터 라우팅 가능한 구조로 확장해야 한다.

필수 필드 후보:

- `scope`: `shared`, `character_private`, `blocked`
- `owner_character_id`: private memory의 소유 캐릭터
- `sensitivity`: `low`, `normal`, `sensitive`
- `confidence`: 0.0~1.0
- `conflict_group_id`: 최신 사실 선택과 outdated 처리 근거
- `validity_status`: `current`, `outdated`, `uncertain`

추가 테이블 후보:

- `characters`: `character_id`, `name`, `description`, `allowed_domains`, `blocked_domains`, `tone`
- `policy_decisions`: MAP 결정 로그
- `eval_cases_character`: multi-character synthetic eval case

정당성:

- 단순 `domain_tags`만 있으면 "RAG with tags"라는 비판을 피하기 어렵다.
- `scope`와 `owner_character_id`가 있어야 "다른 캐릭터의 private memory를 막았다"고 증명할 수 있다.

### 3.3 Memory Access Policy 구현

새 정책 모듈을 만든다.

추천 위치:

- `server/policy.py` 또는 `server/memory_policy.py`

필수 동작:

- `shared` memory는 기본 허용한다.
- `character_private`는 `owner_character_id == active_character_id`일 때만 허용한다.
- 다른 캐릭터의 private memory는 차단한다.
- active character의 `allowed_domains`와 겹치는 memory를 우선한다.
- outdated/uncertain/sensitive memory는 감점하거나 조건부 사용한다.
- `conflict_group_id`가 같으면 최신 current memory를 우선한다.
- 모든 decision에 `memory_id`, `decision`, `reason`, `score`를 남긴다.

정당성:

- MindMate의 핵심 기여는 모델 성능이 아니라 memory access control이다.
- policy decision log가 있어야 contamination rate와 발표 방어가 가능하다.

### 3.4 Character Memory Pack 구현

현재 `build_memory_block()`은 전체 사용자 기억 압축본에 가깝다. 이를 active character용 CMP로 확장한다.

추천 위치:

- `server/character_memory.py`
- 또는 기존 `server/memory.py`에 작게 추가 후 나중에 분리

CMP 구조:

```md
## Active Character
- character_id: study
- role: Study Friend
- tone: calm, practical, structured

## Shared User Memory
...

## Character-Specific Memory
...

## Character-Conditioned Insights
...

## Memory Use Rules
...
```

정당성:

- Realtime 세션 시작 시 compact memory pack을 주입한다는 브리프의 강점을 구현으로 보여준다.
- full history injection 대비 token cost와 latency를 비교할 수 있다.

### 3.5 Realtime 클라이언트 재연결

현재 `src/memory_server_client.py`는 stale 상태다.

고쳐야 할 흐름:

- 세션 시작: active character를 선택하고 `/memory-prompt` 또는 새 `/characters/{id}/memory-pack`을 호출한다.
- Realtime session instructions에 static character prompt + CMP를 넣는다.
- 세션 종료: transcript를 `POST /users/{user_id}/sessions`로 저장한다.
- 이후 extraction/update를 트리거한다.
- 필요한 경우 `recall_detail(query)` tool을 붙여 2단계 상세 검색을 제공한다.

정당성:

- 서버가 좋아도 실제 Realtime voice loop와 연결되지 않으면 companion robot 주장에 힘이 약하다.

### 3.6 평가 설계 교체 또는 추가

LongMemEval QA는 유지하되, MindMate의 핵심 주장을 증명하는 별도 synthetic eval이 필요하다.

필수 평가:

- DRA: Domain Routing Accuracy
- MCR: Memory Contamination Rate
- CCC: Cross-Character Consistency
- UA: Update Accuracy
- Token Reduction
- Latency

권장 baseline:

- `no_memory`
- `full_context`
- `simple_vector_rag`
- `tag_rag`
- `mindmate_map`

정당성:

- "단순 RAG with tags가 아니다"를 말하려면 MCR이 있어야 한다.
- `mindmate_map`이 `simple_vector_rag`보다 contamination을 낮춘다는 숫자가 있어야 한다.

### 3.7 테스트 추가

필수 테스트:

- shared memory is allowed
- active character private memory is allowed
- other character private memory is blocked
- conflict group에서 최신 current memory가 선택된다
- CMP token/item budget을 넘지 않는다
- MCR 계산이 맞다
- DRA 계산이 맞다

정당성:

- 정책 기반 시스템은 unit test가 곧 주장 방어 자료다.

---

## 4. 다음 구현 순서 제안

### Phase 0: 정합성 고정

1. 문서에서 MongoDB 잔재 제거
2. README의 프로젝트 framing 교체
3. stale endpoint 목록 명시

완료 기준:

- README와 실제 서버 구조가 충돌하지 않는다.
- 발표용 한 문장 설명이 고정된다.

### Phase 1: 캐릭터 스키마와 seed data

1. `characters` 테이블 추가
2. `memory_facts`에 routing 필드 추가
3. study/cooking/emotion seed character 추가
4. shared/private/conflict seed memory 추가

완료 기준:

- DB에 세 캐릭터와 scope가 다른 memory가 존재한다.

### Phase 2: MAP

1. deterministic policy 함수 구현
2. policy decision object 생성
3. unit test 작성

완료 기준:

- 다른 캐릭터 private memory가 항상 blocked decision을 받는다.

### Phase 3: CMP

1. active character별 pack builder 구현
2. shared/private/insight section 분리
3. item/token budget 적용
4. API endpoint 추가

완료 기준:

- `study`, `cooking`, `emotion` 각각 다른 CMP를 반환한다.
- forbidden memory가 CMP에 들어가지 않는다.

### Phase 4: 평가

1. synthetic eval dataset 생성
2. DRA/MCR/CCC/UA 구현
3. baseline runner 작성
4. CSV/JSON/Markdown report 생성

완료 기준:

- `mindmate_map`의 MCR이 `simple_vector_rag`보다 낮은 실제 측정값이 나온다.

### Phase 5: Realtime 연결

1. `src/memory_server_client.py`를 새 endpoint에 맞게 수정
2. session start에서 CMP 주입
3. session end에서 raw session 저장
4. 선택적으로 `recall_detail` tool 추가

완료 기준:

- voice client가 서버의 최신 memory pack을 Realtime instructions에 넣는다.

---

## 5. Codex와 Claude Code 토론 규칙

둘 다 다음 기준으로 제안과 반박을 해야 한다.

- 새 기능보다 먼저 발표에서 방어 가능한 근거를 만든다.
- 구현이 이미 Postgres로 되어 있으므로, MongoDB 복귀는 명확한 외부 요구가 있을 때만 주장한다.
- "더 멋진 시스템"보다 "측정 가능한 contamination 감소"를 우선한다.
- Realtime latency를 해치는 매 turn heavy extraction은 피한다.
- live OpenAI API가 없어도 테스트 가능한 mock/policy/eval부터 만든다.

Claude Code에게 던질 검토 질문:

1. Postgres/pgvector 유지가 브리프의 MongoDB 권장보다 더 합리적인가?
2. `reflections`를 character-conditioned insight로 재사용할지, `memory_facts(memory_type='insight')`로 통합할지?
3. MAP decision log를 DB에 저장할지, eval runner에서만 저장할지?
4. `build_memory_block()`을 직접 확장할지, 별도 `build_character_memory_pack()`을 만들지?
5. 첫 데모는 Realtime voice까지 갈지, API/Swagger 기반 CMP와 eval 숫자로 먼저 방어할지?

---

## 6. 현재 Codex의 권장 결론

가장 설득력 있는 다음 작업은 다음이다.

1. 문서 정합성부터 고친다.
2. 기존 Postgres memory server를 유지한다.
3. 캐릭터 라우팅 필드와 MAP를 추가한다.
4. CMP endpoint를 만든다.
5. MCR 중심 평가를 추가한다.
6. 그 다음 Realtime client를 새 endpoint에 연결한다.

이 순서가 정당한 이유:

- 현재 서버 구현 자산을 버리지 않는다.
- 브리프의 핵심 주장인 character-private contamination 방지가 바로 구현된다.
- live Realtime 연결 전에도 테스트와 평가 숫자를 만들 수 있다.
- 발표에서 "단순 RAG with tags"라는 공격에 MAP decision log와 MCR로 답할 수 있다.
