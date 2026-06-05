# MindMate 전략·정당성 노트 (claude2.md)

> 작성일: 2026-06-02
> 목적: **발표·심사 방어용**. 두 가지를 고정한다.
> 1. **왜 PostgreSQL + pgvector인가** (MongoDB 대신) — 교수님이 "왜 쓰는지 모르겠다"고 한 그 질문에 대한 답.
> 2. **발표의 척추** = "캐릭터 인지 메모리 라우팅 + 오염 차단(MCR)" (이전 분석의 Option 1으로 가정).
>
> 전제(사실관계): MongoDB는 외부에서 **강제된 적 없다**. 오히려 교수님이 사용 이유에 의문을 표했다.
> Postgres+pgvector 전환은 Claude의 추천이었고, 그 결정의 정당성을 여기서 명문화한다.

---

## 1. 왜 PostgreSQL + pgvector인가 (정당성)

### 1.0 먼저, 질문을 바로 세우기

질문을 **"Postgres가 MongoDB보다 좋은 DB인가?"** 로 던지면 답이 없다(둘 다 좋은 DB이고 용도가 다르다).
올바른 질문은 이것이다:

> **"우리 시스템의 *핵심 동작*이 무엇이고, 그 동작을 *네이티브로* 가장 단순하게 처리하는 엔진은 무엇인가?"**

이렇게 바꾸면 답이 하나로 좁혀진다. "유행이라 바꿨다"가 아니라 **"데이터의 본질이 바뀌어서 바꿨다"** 가 핵심 논리다.

### 1.1 쉬운 말로 (DB를 몰라도 이해되는 비유)

- **MongoDB(문서 DB)** = "일기장 서랍". 날짜별로 자유로운 형식의 글을 던져 넣기 좋다. "형식이 제각각인 글뭉치"를 보관하는 데 강하다.
- **PostgreSQL(관계형 DB) + pgvector** = "정리된 도서관 + 의미 검색기".
  - 책(사실)마다 **꼬리표**(누구 소유인지 `owner_character_id`, 공유인지 `scope`, 아직 유효한지 `valid_until`)가 붙어 있고,
  - 책끼리 **연결**(세션 ↔ 거기서 뽑은 사실)이 걸려 있으며,
  - "이 내용이랑 **의미가 비슷한** 책 찾아줘"를 임베딩 거리로 해주는 게 **pgvector**다.

우리가 만든 건 "일기장 서랍"이 아니라 **"꼬리표 달린 사실들 + 의미 검색"** 이다. 그래서 도서관 쪽 도구가 맞다.

### 1.2 이 프로젝트의 핵심 동작 3가지

우리 메모리 레이어가 매번 하는 일은 정확히 이 셋이다:

1. **의미 기반 검색 (vector / semantic search)**
   사용자 발화와 *의미가 가까운* 과거 기억을 찾는다. 키워드 일치가 아니라 **임베딩 벡터 간 거리(코사인)** 계산. (`memory_facts.embedding VECTOR(1536)`, HNSW 인덱스)
2. **구조적 필터링 + 조인 (relational filtering / joins)**
   "이 **캐릭터가 접근 가능한** scope의, **만료 안 된**, **충돌그룹 내 최신** 사실만." → `WHERE scope=... AND valid_until > now()` + 세션↔사실 FK 조인.
3. **정합성 있는 갱신 (transactional update)**
   Mem0식 `ADD / UPDATE / NOOP / CONFLICT`, 망각(`valid_until`) — 기존 사실을 **안전하게** 갱신·만료. (ACID 트랜잭션)

### 1.3 두 엔진이 이 3가지를 어떻게 다루나

| 핵심 동작 | PostgreSQL + pgvector | MongoDB |
|---|---|---|
| ① 의미 기반 벡터 검색 | **네이티브** (pgvector, HNSW 인덱스, `<=>` 코사인) — 검색이 DB 기본 기능 | 벡터 검색이 코어 기능이 아니라 별도 인덱스/설정·외부 벡터스토어를 덧대야 함 |
| ② 구조적 필터링·조인 | **본령** (SQL `WHERE`, FK, 조인, 제약) | 조인·외래키 제약이 1급 시민이 아님(문서 단위 설계) |
| ③ 정합성 있는 갱신 | **ACID 트랜잭션** | 트랜잭션 있으나 위 ①②와 한 엔진에서 안 묶임 |

→ 핵심은 "Mongo로는 못 한다"가 **아니다**. Mongo로도 *저장은* 된다. 다만 우리 데이터는 ①②③을 **동시에·한 엔진에서** 필요로 하는데, 그걸 한 곳에서 묶어주는 쪽이 Postgres+pgvector라는 것이다. (자세한 솔직한 한계는 §1.6)

### 1.4 결정적 한 줄 — "라우팅 = 벡터검색 + WHERE 절"

발표의 척추(캐릭터 라우팅)는 기술적으로 곧 **"벡터 유사도 검색 결과를 scope / owner_character_id로 거르는 것"** 이다.
Postgres+pgvector는 이걸 **단 하나의 SQL 쿼리**로 한다:

```sql
SELECT *
FROM   memory_facts
WHERE  user_id = %(user)s
  AND  (scope = 'shared' OR owner_character_id = %(active_char)s)  -- ② 라우팅 = 그냥 WHERE 절
  AND  valid_until > now()                                        -- ③ 망각(만료 제외)
ORDER BY embedding <=> %(query_vec)s                              -- ① 의미 검색(코사인)
LIMIT  %(k)s;
```

**검색 + 라우팅 + 망각이 한 엔진·한 쿼리.** 이게 우리 기여(캐릭터 라우팅)를 *구현하기에도, 발표에서 증명하기에도* 가장 단순하고 방어 가능한 형태다. MongoDB였다면 이 한 줄이 서로 다른 시스템 3개로 쪼개진다.

### 1.5 교수님 지적의 정확한 의미 & 우리 답

**교수님이 실제로 한 말**: *"이 데이터는 굳이 MongoDB일 필요가 없다."*
이건 "Mongo가 틀렸다"가 아니라 **"이 데이터의 성격이 문서 DB(Mongo)의 강점과 안 맞는다"** 는 지적이다. 정확한 지적이다.

- 초기 설계는 **"날짜별 일기 / 할일 / 감정"** 같은 반정형 문서를 날짜 키로 저장하는 모델이었다 (`interactions / diaries / tasks / emotion_analyses`). 그땐 문서 DB가 자연스러웠다.
- **피벗하면서 데이터의 본질이 바뀌었다**: "날짜별 자유 문서" → **"임베딩을 가진 사실 + 사실 간 관계 + 접근 권한(scope)"**.
- 문서 DB의 강점(스키마 자유도·반정형 문서)은 더 이상 필요 없어졌고, 오히려 **의미검색·조인·정합성 갱신**이 필요해졌다.
- 즉 **"굳이 Mongo일 필요가 없다"는 지적은 곧 "이 데이터는 관계형+벡터에 더 맞는다"는 뜻**이고, 그래서 옮긴 것이다. (이 한 문장이 교수님 질문의 정면 답이다.)

### 1.6 솔직한 한계 (선제 방어) — 가장 중요

**선을 분명히 하자: "반드시 Postgres여야만 한다"는 절대적 강제는 없다.**
- Mongo로도 이 데이터를 *저장*하고 운영할 수는 있다. 교수님도 "Mongo 쓰지 마라"가 아니라 "굳이 Mongo일 필요는 없다"고 한 것이다. 우리도 "Mongo는 불가능하다"고 **과장하지 않는다.**
- 그래서 우리 주장은 **"Postgres가 무조건 우월"이 아니라 "이 용도(fit-for-purpose)에 더 맞다"** 이다. 이렇게 정직하게 말해야 어떤 반박에도 안 흔들린다.

**그럼 왜 굳이 옮겼나 (옮긴 쪽의 근거):**
1. 데이터가 **구조적**(사실 + 관계 + scope/owner/valid_until)이라 관계형 모델·조인·제약이 자연스럽다.
2. 핵심 동작인 **의미검색이 DB 기본 기능(pgvector)** 이라, 별도 벡터스토어를 따로 두지 않아도 된다 → 시스템이 하나로 단순해진다.
3. 무엇보다 **새 헤드라인(캐릭터 라우팅) = "벡터검색 결과 + scope WHERE 절"** 이라, §1.4의 SQL 한 쿼리로 끝난다. 구현·증명이 가장 단순하다.

**확장성 반박 대비**: Mongo의 강점은 수평 확장·스키마 자유도다. 그러나 **우리 병목은 거기가 아니다** — 단일 사용자 + 소수 캐릭터 + 수천~수만 fact 규모이고, 진짜 병목은 "정확한 라우팅 + 의미검색"이다. 규모가 아니라 **정합성·검색 정확도**가 관건이라 Postgres가 맞다.

### 1.7 발표용 30초 방어 멘트 (그대로 외워도 됨)

> "지적하신 대로 이 데이터는 **굳이 MongoDB일 필요는 없습니다.** 그리고 솔직히 반드시 Postgres여야만 하는 절대적 이유도 없습니다 — Mongo로도 저장은 됩니다. 다만 저희 시스템의 핵심 동작은 세 가지입니다: ① 의미가 가까운 기억을 찾고, ② 캐릭터 권한(scope)으로 거른 뒤, ③ 최신·유효한 사실만 쓰는 것. 데이터가 **'날짜별 일기'에서 '임베딩을 가진 관계형 사실'로 바뀌면서**, 이 세 가지를 **한 엔진에서 SQL 한 쿼리**로 처리하는 PostgreSQL + pgvector가 더 잘 맞게 됐습니다. 특히 저희 핵심 기여인 캐릭터 라우팅이 그냥 벡터검색에 `WHERE scope` 조건 하나 붙이는 형태라, 구현이 가장 단순해집니다. 즉 우월해서가 아니라 **이 용도에 가장 잘 맞아서** 선택한 것입니다."

---

## 2. 발표의 척추 (Option 1 가정: 캐릭터 메모리 라우팅 + 오염 차단)

### 2.1 고정할 한 줄 주장

> **MindMate is a character-aware long-term memory routing layer for a Realtime LLM companion robot.**
> (Realtime LLM 동반자 로봇을 위한, 캐릭터 인지 장기기억 라우팅 레이어)

**말하면 안 되는 주장 (방어 불가 → 즉시 제거):**
- ❌ MindMate는 새 MoE 모델이다 / LLM을 학습시킨다 / 모델 자체가 사용자를 기억한다
- ❌ 단순 RAG보다 모든 면에서 항상 우월하다

**말해야 하는 주장:**
- API 기반 Realtime LLM은 런타임에 가중치를 못 바꾼다 → 장기기억은 **외부 DB + retrieval / prompt / session.update / tool call**로 구현한다.
- 우리 기여는 추출 알고리즘 자체가 아니라, **한 사용자와 여러 AI 캐릭터 사이에서 공유기억과 캐릭터별 비공개기억을 라우팅하고, 오염(contamination)을 측정·차단하는 정책과 평가 프로토콜**이다.

### 2.2 진짜 기여 = 우리가 *이길 수 있는* 지점

- QA 정확도로 프레이밍하면 우리(T3 8/10)는 평범한 Mem0(10/10)에게 **잘해야 무승부**다 → 헤드라인으로 부적합.
- **MCR(Memory Contamination Rate, 오염률)** 은 Mem0·단순 RAG엔 **scope 개념 자체가 없어** 우리가 *이기는* 지표다.
- 프로젝트 이름이 이미 **"캐릭터 특화"** → 이 프레이밍은 마케팅 단어를 **측정 가능한 기술 주장**으로 바꾼다.

### 2.3 측정 지표 (MCR 중심)

| 지표 | 의미 | 역할 |
|---|---|---|
| **MCR** (Memory Contamination Rate) | 다른 캐릭터의 비공개 기억이 새어 들어간 비율 | **헤드라인** — 우리가 이김 |
| DRA (Domain Routing Accuracy) | active 캐릭터 도메인에 맞는 기억을 올린 정확도 | 보조 |
| CCC (Cross-Character Consistency) | 캐릭터 바뀔 때 공유기억 일관성 | 보조 |
| UA (Update Accuracy) | 충돌그룹 내 최신값 선택 정확도 | 보조 |
| Token Reduction / Latency | full context 대비 토큰·지연 절감 | 효율 근거 |

**비교 baseline:** `no_memory` / `full_context` / `simple_vector_rag` / `tag_rag` / **`mindmate_map`**
→ 핵심 입증: **`mindmate_map`의 MCR이 `simple_vector_rag`보다 낮다**는 실제 측정값.

### 2.4 유지 / 추가 / 버릴 것

**▶ 유지 (자산, 버리지 말 것)**
- PostgreSQL + pgvector 파이프라인 전체 (extract→embed→consolidate→forget→reflect→prompt).
- **계층형 2단 / `recall_detail`** — 헤드라인에서 *보조 기능*으로 강등. CMP의 "2단 정밀검색"으로 재활용 + q03·q04 회복용. 폐기 X.
- Mem0 비교 + LongMemEval QA — **2차 baseline**으로만 유지(표준 QA 경쟁력 증명용).

**▶ 추가 (새 기여, Codex 채택)**
1. 스키마: `scope`(shared/character_private/blocked), `owner_character_id`, `confidence`, `conflict_group_id`, `validity_status` + `characters`·`policy_decisions` 테이블.
2. **MAP** (Memory Access Policy): 결정론적 정책 + **모든 결정을 `policy_decisions`에 영속 로그**.
3. **CMP** (Character Memory Pack): 기존 `build_memory_block`을 *재사용하는* 별도 `build_character_memory_pack()` (사용자 단위 경로는 유지).
4. **MCR 중심 평가** + baseline 5종.

**▶ 버리거나 우선순위 내릴 것**
- 버림: "새 모델 / MoE / 모델이 기억한다" 류 표현 전부.
- 디강조: "QA에서 Mem0를 이긴다"는 메인 스토리 → 사실이 아님. **"공정 gpt-4o-mini 재측정"은 삭제 X, 단 발표 척추에서 내림.**
- 순서: "계층형 먼저"가 아니라 **"캐릭터 스키마→MAP→CMP→MCR 먼저"**. 차별점을 먼저 짓고 무승부 지표는 나중에.

### 2.5 구현 순서 (Phase 0~5)

| Phase | 내용 | 완료 기준 |
|---|---|---|
| **0** 정합성 | 문서의 MongoDB 잔재 제거, framing 통일, stale endpoint 명시 | README와 실제 서버 구조 불일치 0 |
| **1** 캐릭터 스키마 | `characters` 테이블 + `memory_facts` 라우팅 필드 + study/cooking/emotion seed | scope 다른 기억이 DB에 존재 |
| **2** MAP | 결정론적 정책 함수 + decision 로그 + unit test | 다른 캐릭터 private는 항상 blocked |
| **3** CMP | 캐릭터별 pack builder + section 분리 + token budget + endpoint | 캐릭터마다 다른 CMP 반환, 금지 기억 미포함 |
| **4** 평가 | synthetic eval + MCR/DRA/CCC/UA + baseline runner + report | `mindmate_map` MCR < `simple_vector_rag` 실측 |
| **5** Realtime | `src/memory_server_client.py` 재배선, 세션시작 CMP 주입, 종료 시 저장, `recall_detail` | voice client가 최신 CMP를 Realtime instructions에 주입 |

> **첫 데모 권장**: Realtime voice 전에 **Swagger/CMP + MCR 숫자로 먼저 방어**. live OpenAI API 없이도 mock/policy/eval로 입증 가능하게.

---

## 3. 예상 공격과 방어

| 예상 질문/공격 | 방어 |
|---|---|
| "왜 MongoDB 안 쓰고 Postgres?" | §1.7 30초 멘트 — "데이터가 날짜일기→임베딩 관계형 사실로 바뀌었다. 벡터검색+권한필터+갱신이 한 쿼리." |
| "이거 그냥 RAG with tags 아니냐?" | `policy_decisions` 로그 + **MCR 실측**으로 "tag_rag보다 오염 낮음" 제시. 태그가 아니라 **scope 기반 접근 차단 정책**. |
| "Mem0보다 QA 점수 낮던데?" | "QA는 2차 지표. 헤드라인은 **오염 차단(MCR)** — Mem0엔 scope 개념이 없어 측정조차 안 됨. 디테일은 계층형 2단으로 회복." |
| "확장성은 Mongo가 낫지 않냐?" | §1.6 — "우리 병목은 확장이 아니라 라우팅 정확도. fit-for-purpose." |
| "LLM이 기억하는 거 아니냐?" | "API LLM은 가중치 못 바꿈. 기억은 외부 DB + retrieval/prompt. 우리는 그 **라우팅 레이어**." |

---

## 4. 미결 / 확인 필요

- [ ] **발표 척추 최종 확정**: 본 문서는 Option 1(라우팅+MCR) 가정으로 작성됨. 교수님 피드백으로 "장기기억 QA"가 더 원하는 그림이면 §2를 조정.
- [ ] (해결됨) MongoDB 강제 여부 → **강제 아님**. 교수님도 의문 표함. Postgres 유지 확정.
- [ ] Codex 미결 답(권장): reflections에 nullable `character_id` 추가(메모리에 insight 안 섞음) / MAP 로그는 **DB 영속** / CMP는 **별도 builder** / 첫 데모는 **숫자 먼저**.
