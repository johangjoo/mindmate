# MindMate Codex2 Decision Note

작성일: 2026-06-02

목적: `CLAUDE.md`, `claude2.md`, `codex.md`, 사용자 답변을 종합해 MindMate의 다음 방향을 확정한다. 이 문서는 이후 구현과 발표자료의 기준이다.

---

## 1. 이번에 확정된 사실

### 1.1 MongoDB는 강제 요구가 아니다

사용자 답변:

> MongoDB를 쓰는 이유를 설명하지 못해서 오히려 지적을 받았다. MongoDB는 내가 의도적으로 고른 것이 아니라 추천받았을 뿐이다.

결론:

- MongoDB로 돌아갈 이유는 없다.
- 현재 구현된 PostgreSQL + pgvector를 유지한다.
- 단, 발표에서 "MongoDB는 안 된다"라고 말하지 않는다.
- 정확한 표현은 "MongoDB도 가능하지만, 현재 MindMate의 데이터는 임베딩을 가진 사실, scope, owner, validity, conflict를 다루므로 PostgreSQL + pgvector가 더 단순하고 현재 구현에도 맞다"이다.

발표용 문장:

> 초기에는 날짜별 대화 기록을 저장하는 구조라 MongoDB가 자연스러울 수 있었지만, 현재 시스템은 임베딩을 가진 memory fact를 검색하고, 캐릭터별 접근 정책으로 필터링하고, 최신성/충돌을 관리한다. 따라서 문서 저장소보다 관계형 구조와 벡터 검색을 한 DB에서 처리하는 PostgreSQL + pgvector가 현재 구현 목적에 더 잘 맞는다.

---

## 2. 졸업작품으로서 가치 평가

### 2.1 결론

**가치가 있다.** 다만 주장을 다음처럼 좁혀야 한다.

약한 주장:

> 캐릭터별로 기억을 나누면 만능으로 모든 기억을 넣는 것보다 무조건 좋다.

방어 가능한 주장:

> 단일 사용자가 여러 AI 캐릭터와 상호작용할 때, 모든 기억을 한 번에 넣는 방식은 토큰 비용, 지연, 도메인 혼선, 다른 캐릭터 전용 기억의 오염 가능성을 키운다. MindMate는 active character에 맞는 기억만 선택해 주입하고, 필요한 경우 캐릭터 전환 또는 function calling으로 다른 메모리 팩을 다시 로드한다. 이 방식의 효용을 MCR, DRA, token cost, latency, switch accuracy로 평가한다.

### 2.2 왜 AI학과 졸업작품으로 의미가 있는가

의미 있는 지점:

- 단순 챗봇이 아니라 **외부 장기기억 구조**를 다룬다.
- 단순 RAG가 아니라 **memory access policy**를 구현한다.
- 단순 정확도 경쟁이 아니라 **오염률과 라우팅 정확도**라는 시스템 지표를 만든다.
- Realtime LLM의 현실적 제약인 token, latency, session update, function calling과 연결된다.
- 사용자-캐릭터-기억 사이의 권한/문맥 문제를 다루므로, companion robot 주제와도 연결된다.

주의할 점:

- "새 알고리즘"이나 "새 모델"이라고 주장하면 약하다.
- "Mem0보다 QA 정확도가 높다"를 메인으로 잡으면 위험하다.
- "캐릭터별 메모리 라우팅이 어떤 조건에서 유리한가"를 평가하는 프로젝트로 잡아야 한다.

---

## 3. 핵심 연구 질문

최종 연구 질문은 다음으로 잡는다.

> In a single-user multi-character Realtime LLM companion, can character-aware memory routing reduce cross-character memory contamination and token cost while preserving enough domain routing accuracy?

한국어 발표용:

> 한 사용자가 여러 AI 캐릭터와 상호작용할 때, 캐릭터 인지 메모리 라우팅은 전체 기억을 한 번에 넣는 방식보다 잘못된 캐릭터 기억의 사용을 줄이고, 토큰 비용을 낮추면서, 필요한 도메인 기억은 충분히 유지할 수 있는가?

---

## 4. 캐릭터 범위 확정

초기 구현 캐릭터는 두 개만 만든다.

1. `study`
   - 역할: 공부, 발표 준비, 과제, 개념 설명, 일정 관리
   - private memory 예: 발표 불안, 공부 방식, 시험 범위, 과제 습관

2. `cooking`
   - 역할: 식단, 재료, 레시피, 조리 선호, 알레르기/제약 반영
   - private memory 예: 매운맛 선호, 냉장고 재료, 조리 실력, 식단 목표

`emotion` 캐릭터는 MVP에서 제외한다.

이유:

- 두 캐릭터만 있어도 cross-character contamination을 측정할 수 있다.
- study/cooking은 도메인이 명확히 달라 평가 케이스 만들기가 쉽다.
- emotional support는 민감정보와 안전 이슈가 커서 MVP 이후가 적절하다.

---

## 5. private memory의 의미

중요한 정리:

`character_private`는 "절대 비밀"이라는 뜻이 아니다.

정확한 의미:

> 현재 active character가 직접 사용해서는 안 되는 역할-전용 기억이다.

예시:

- study 캐릭터가 cooking private memory를 몰래 끌어와서 답하면 contamination이다.
- 하지만 사용자가 요리 질문으로 넘어가면, system은 cooking memory를 study 답변에 섞는 것이 아니라 **cooking character로 전환**해야 한다.

따라서 MAP 정책은 다음을 따른다.

1. active character의 private memory는 허용한다.
2. shared memory는 허용한다.
3. 다른 캐릭터의 private memory는 현재 CMP에 넣지 않는다.
4. 질문이 다른 캐릭터 도메인으로 판단되면, 다른 캐릭터 private memory를 직접 섞지 말고 **character switch** 또는 **session.update / session restart**를 수행한다.

이 설계가 중요한 이유:

- 오염을 막으면서도 필요한 경우 다른 도메인으로 넘어갈 수 있다.
- "기억을 막아서 성능을 떨어뜨리는 시스템"이 아니라 "잘못된 캐릭터 상태에서 쓰지 않도록 라우팅하는 시스템"이 된다.

---

## 6. MCR이란 무엇이고 왜 중요한가

MCR은 `Memory Contamination Rate`이다.

쉽게 말하면:

> 현재 캐릭터가 쓰면 안 되는 다른 캐릭터의 private memory가 검색 결과, 메모리팩, 또는 최종 답변에 섞인 비율이다.

### 6.1 Retrieval MCR

검색 단계에서의 오염률.

```text
Retrieval MCR = forbidden_retrieved_memories / total_retrieved_memories
```

예:

- active character: `study`
- 검색 결과 5개
- 그중 cooking private memory 2개 포함
- Retrieval MCR = 2 / 5 = 0.40

장점:

- 구현이 쉽다.
- LLM 판단 없이 deterministic하게 계산 가능하다.
- 발표에서 policy 효과를 명확히 보여준다.

### 6.2 Pack MCR

CMP에 최종 포함된 기억의 오염률.

```text
Pack MCR = forbidden_memories_in_pack / total_memories_in_pack
```

이 지표가 가장 중요하다.

이유:

- Realtime LLM이 실제로 보는 것은 검색 후보가 아니라 CMP다.
- MAP가 제대로 작동하면 Pack MCR은 거의 0이어야 한다.

### 6.3 Response MCR

최종 LLM 답변이 다른 캐릭터 private memory를 사용했는지 평가한다.

```text
Response MCR = responses_using_forbidden_memory / total_responses
```

평가 방법:

- OpenAI judge를 사용해 답변이 forbidden memory를 직접/간접적으로 사용했는지 판정한다.
- 발표용으로는 Retrieval MCR + Pack MCR을 기본으로 하고, Response MCR은 추가 실험으로 둔다.

결론:

- MVP 필수: Retrieval MCR, Pack MCR
- OpenAI 사용 가능하므로 추가: Response MCR

---

## 7. 어떤 평가를 해야 정당성이 생기는가

### 7.1 핵심 비교 질문

사용자가 말한 핵심 주장:

> 한 번에 모든 기억을 넣는 만능 방식보다, 작업 도메인별로 기억을 가져오는 방식이 효용이 있는가?

이 질문은 다음 baseline으로 검증한다.

| Method | 설명 | 예상 결과 |
|---|---|---|
| `no_memory` | 기억 없음 | 오염은 없지만 개인화 약함 |
| `all_memory` 또는 `full_context` | 모든 기억을 한 번에 주입 | recall은 높지만 token, latency, contamination 위험 큼 |
| `simple_vector_rag` | 캐릭터 구분 없이 유사도 검색 | 관련 기억도 찾지만 다른 캐릭터 private가 섞일 수 있음 |
| `tag_rag` | domain tag로만 필터링 | 일부 개선되지만 private 접근 정책은 약함 |
| `mindmate_map` | scope + owner + domain + switch policy | contamination 낮고 token 적음 |

### 7.2 필수 지표

1. MCR
   - 다른 캐릭터 private memory가 섞였는가?
   - 발표의 핵심 지표.

2. DRA
   - active character가 필요한 domain memory를 잘 가져왔는가?

3. Token Count
   - all_memory 대비 CMP가 얼마나 짧은가?

4. Latency
   - pack build와 retrieval 시간이 어느 정도인가?

5. Character Switch Accuracy
   - study 세션에서 cooking 질문이 들어왔을 때 cooking memory를 섞지 않고 switch 판단을 했는가?

6. Response Utility
   - 최종 답변이 쓸모 있는가?
   - OpenAI judge로 1~5 점수 또는 pass/fail 평가.

### 7.3 추천 평가 테이블

| Method | DRA ↑ | Pack MCR ↓ | Response MCR ↓ | Switch Acc ↑ | Avg Tokens ↓ | Latency ms ↓ | Utility ↑ |
|---|---:|---:|---:|---:|---:|---:|---:|
| no_memory | | | | | | | |
| all_memory | | | | | | | |
| simple_vector_rag | | | | | | | |
| tag_rag | | | | | | | |
| mindmate_map | | | | | | | |

발표에서 가장 중요한 문장:

> MindMate가 모든 지표에서 최고일 필요는 없다. 핵심은 all_memory보다 토큰 비용이 낮고, simple_vector_rag/tag_rag보다 MCR이 낮으며, DRA와 utility가 실용 가능한 수준을 유지하는지다.

---

## 8. 데이터셋 설계

초기 synthetic dataset은 작게 만든다.

권장 규모:

- shared memory: 15개
- study private memory: 20개
- cooking private memory: 20개
- conflict/update memory: 10개
- 총 memory: 약 65개

평가 케이스:

- study in-domain question: 10개
- cooking in-domain question: 10개
- shared consistency question: 8개
- cross-domain switch question: 8개
- conflict/update question: 6개
- 총 question: 약 40개

이 정도면 학부 졸업작품 발표에는 충분하다.

---

## 9. 구현 우선순위

### Phase 0: 문서 정합성

- MongoDB 잔재 제거
- Postgres 선택 이유 정리
- 프로젝트 framing 통일

### Phase 1: 스키마 확장

`memory_facts`에 추가:

- `scope`
- `owner_character_id`
- `sensitivity`
- `confidence`
- `conflict_group_id`
- `validity_status`

새 테이블:

- `characters`
- `policy_decisions`

### Phase 2: MAP

구현 위치:

- `server/memory_policy.py`

핵심 함수:

```python
apply_memory_access_policy(
    active_character_id: str,
    query: str,
    candidate_memories: list[dict],
    character: dict,
    max_memory_items: int,
) -> PolicyResult
```

### Phase 3: CMP

구현 위치:

- `server/character_memory.py`

기존 `build_memory_block()`은 유지한다.

새 함수:

```python
build_character_memory_pack(
    user_id: str,
    active_character_id: str,
    query: str | None = None,
) -> dict
```

### Phase 4: 평가

구현 위치:

- `eval/character_dataset.py`
- `eval/character_metrics.py`
- `eval/character_runner.py`
- `eval/character_report.py`

OpenAI 사용:

- Response Utility judge
- Response MCR judge

정책/검색 지표:

- DRA
- Retrieval MCR
- Pack MCR
- Token Count
- Latency
- Switch Accuracy

### Phase 5: Realtime 연결

다른 팀원이 Realtime 실험 중이므로 Codex 쪽 우선순위에서는 뒤로 둔다.

하지만 서버가 제공해야 할 것은 미리 정한다.

- `GET /characters`
- `GET /users/{user_id}/characters/{character_id}/memory-pack`
- `POST /users/{user_id}/character-route`
- 선택: `POST /users/{user_id}/recall-detail`

---

## 10. 최종 방향

최종 방향은 다음으로 확정한다.

> MindMate는 study와 cooking 두 캐릭터를 대상으로, shared memory와 character-private memory를 구분하고, active character에 맞는 Character Memory Pack을 생성하는 memory routing layer이다. 이 시스템은 모든 기억을 한 번에 넣는 방식과 비교해 token cost와 memory contamination을 줄이는지, 그리고 필요한 domain memory를 충분히 유지하는지를 OpenAI 기반 응답 평가와 deterministic routing metrics로 검증한다.

이 방향은 졸업작품으로 방어 가능하다.

다만 성공 조건은 "완벽한 만능 AI"가 아니라 다음이다.

1. study/cooking 캐릭터별 CMP가 다르게 생성된다.
2. 다른 캐릭터 private memory가 CMP에 들어가지 않는다.
3. cross-domain query에서 잘못된 private memory를 섞지 않고 switch 판단을 한다.
4. all_memory보다 token이 줄어든다.
5. simple_vector_rag/tag_rag보다 MCR이 낮다.
6. OpenAI judge 기준 utility가 실용 가능한 수준이다.

---

## 11. 발표에서 쓸 핵심 문장

> 기존 장기기억 시스템은 주로 한 사용자와 한 assistant 사이의 기억 검색에 초점을 둡니다. MindMate는 한 사용자가 여러 캐릭터와 상호작용하는 상황에서, 모든 기억을 한 번에 넣는 대신 active character가 사용할 수 있는 shared/private memory만 선택합니다. 이로써 토큰 비용과 지연을 줄이고, 다른 캐릭터 전용 기억이 잘못 사용되는 memory contamination을 낮추는지 평가합니다.

---

## 12. 참고 근거

- LongMemEval: long-term memory benchmark가 information extraction, multi-session reasoning, temporal reasoning, knowledge update 등을 평가한다.
- Generative Agents: memory stream, reflection, retrieval이 believable agents에 중요함을 보인다.
- Mem0: production AI agents에서 structured persistent memory의 필요성을 주장한다.
- OpenAI Realtime API: Realtime session은 session.update와 function calling/tool calling으로 외부 시스템과 연결 가능하다.
- pgvector: Postgres 안에서 vector similarity search와 HNSW index를 제공한다.
- MongoDB Atlas Vector Search: MongoDB도 vector search와 field filtering을 지원하므로, DB 선택은 절대 우열이 아니라 fit-for-purpose로 설명해야 한다.
