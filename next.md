# MindMate 다음 작업 계획 (next.md)

> 작성일: 2026-06-03
> 근거: [`claude3.md`] vs [`codex3.md`] 비교·종합. 전략 프레이밍은 [`claude2.md`], 진행상태는 [`HANDOFF.md`].
> 발표용 가치·연구·사용 자료(이 계획에 *안 들어간* narrative)는 **`result1.docx`** 참조.

---

## 0. 판정 한 줄

> **실행 계획의 backbone = codex3.md** (캐릭터 라우팅을 스키마·MAP·CMP·MCR·judge·시드·Step 1~9까지 *바로 구현 가능*하게 분해함).
> **방법론 정당성·발표 narrative = claude3.md** (지형도 10종 + "버린 것도 자산" 논리) → `result1.docx`로 보냄.
> claude3 고유 개선안(MemoryBank 망각강화·RAPTOR·raw_sessions fallback)은 *헤드라인(MCR) 임팩트가 낮아* 보류(§3 사유).

---

## 1. 두 문서 비교 (어느 쪽이 더 나은가)

| 작업 영역 | claude3.md | codex3.md | 채택 | 이유 |
|---|---|---|---|---|
| 방법론 지형도/정당성 | **강함**(A~J 10종 표) | 보통(흐름 중심) | claude3 → `result1.docx` | 발표 narrative에 적합 |
| 발표 슬라이드 구성 | 측정 스토리 | **강함**(9슬라이드) | codex3 | 구성이 더 완성형 |
| 캐릭터 스키마 | 개략 | **강함**(컬럼 전부 명시) | codex3 | 즉시 DDL 가능 |
| MAP(접근정책) | 개념만 | **강함**(모듈·동작) | codex3 | 파일·로직 명시 |
| CMP(캐릭터 팩) | 개념만 | **강함**(+endpoint) | codex3 | 즉시 구현 |
| 평가 지표 | token/cost/acc/latency | **강함**(+MCR 3분할·UA·Switch) | codex3 | MCR 세분화가 발표 핵심 |
| judge 설계 | 없음 | **강함**(3종 JSON) | codex3 | 즉시 사용 |
| 시드 데이터셋 | 없음 | **강함**(65 mem/40 case) | codex3 | 즉시 사용 |
| 코드 버그 발견 | 놓침 | **잡음**(valid_until 주석↔SQL) | codex3 | quick fix |
| 망각 개선(MemoryBank) | **고유** | 없음 | 보류 | MCR 임팩트 낮음(§3) |
| 압축 트리(RAPTOR) | **고유** | 없음 | 보류 | scope(§3) |
| 추출누락 fallback | **고유** | 없음 | 선택(저우선) | 2단 보강 아이디어 |
| KG/A-Mem 보류 근거 | 있음 | 있음 | 둘 다 병합 | |

→ **codex3가 실행 계획에서 더 우수**. claude3는 정당성·발표 자료에서 보완. 둘을 합쳐 아래 계획 확정.

---

## 2. 확정 작업 계획 (채택 — 우선순위순)

> 비용 원칙: DDL·정책·시드는 무료/무위험 → 먼저. LLM 채점/추출은 묶어서 1회, **실행 전 비용 안내**.

### Phase 0 — 정합성·quick fix (무료, 즉시)  ※출처: codex3 Step1 + §6.1, claude2 §2.5
- [ ] `README.md`·`server/README.md`·`docs/PROJECT_STRUCTURE.md`의 **MongoDB 잔재 제거**, framing을 "long-term memory layer + character-aware routing"으로 통일.
- [ ] **버그 수정**: `build_memory_block()` 주석 "valid_until 필터 미적용" → 실제 SQL은 만료 제외하므로 **주석/문서를 코드에 맞춤**.
- 완료기준: README와 실제 서버 구조 불일치 0.

### Phase 1 — 캐릭터 스키마 + 시드 (무료 DDL + 소량)  ※출처: codex3 Step2~3
- [ ] `memory_facts`에 라우팅 필드 추가(멱등 ALTER): `scope`, `owner_character_id`, `sensitivity`, `confidence`, `conflict_group_id`, `validity_status`, `summary_for_prompt`.
- [ ] `characters` 테이블 추가(character_id, name, description, allowed_domains[], blocked_domains[], tone).
- [ ] `reflections.character_id` nullable 추가(캐릭터별 통찰).
- [ ] `policy_decisions` 테이블 추가(MAP 결정 로그).
- [ ] 시드: **study/cooking** 캐릭터 + shared 15 / study-private 20 / cooking-private 20 / conflict·update 10 ≈ 65 memory.
- 완료기준: scope 다른 기억과 두 캐릭터가 DB에 존재.

### Phase 2 — MAP (무료, 결정론)  ※출처: codex3 Step4
- [ ] `server/memory_policy.py`: shared 허용 / active-char private 허용 / 타 char private 차단 / allowed_domains 우선 / outdated·uncertain·sensitive 감점 / conflict_group 최신 우선.
- [ ] 모든 결정을 `policy_decisions`에 `{memory_id, decision, reason, score}` 로깅.
- 완료기준: 타 캐릭터 private는 **항상 blocked** (unit test).

### Phase 3 — CMP (소량 임베딩)  ※출처: codex3 Step5
- [ ] `server/character_memory.py`: `build_character_memory_pack()` (기존 `build_memory_block` 재사용, section 분리: Active Character / Shared / Character-Specific / Insights / Memory Use Rules).
- [ ] item/token budget 적용. API: `GET /users/{id}/characters/{cid}/memory-pack`.
- 완료기준: study/cooking이 **다른 CMP** 반환, forbidden memory 미포함.

### Phase 4 — 2단 recall_detail + character-route (저비용)  ※출처: codex3 Step6,9 + claude3 §7-1
- [ ] `POST /users/{id}/recall-detail`: `retrieve_ranked` 래핑 → Realtime function calling 연결용 contract.
- [ ] `POST /users/{id}/character-route`: cross-domain 질의 시 switch 판단.
- 완료기준: 압축(1단) + 온디맨드(2단)로 q03·q04 회복.

### Phase 5 — 캐릭터 평가 (LLM 비용 발생 → 묶어서)  ※출처: codex3 Step7~8, §7
- [ ] `eval/character_dataset.py`/`character_metrics.py`/`character_runner.py`/`character_report.py`.
- [ ] 지표: **Memory Accuracy, DRA, Retrieval MCR, Pack MCR, Response MCR, UA, Switch Accuracy, Token Reduction, Latency, Cost**.
- [ ] baseline 5종: `no_memory / all_memory / simple_vector_rag / tag_rag / mindmate_map`.
- [ ] OpenAI judge 3종: utility / contamination / switch.
- 완료기준: **`mindmate_map` Pack MCR < `simple_vector_rag`·`tag_rag`** 실측.

### Phase 6 — Realtime 재배선 (무료)  ※출처: codex3 §3.4, HANDOFF §4-4
- [ ] `src/memory_server_client.py` → 새 엔드포인트. 세션시작 CMP 주입, 종료 시 raw session 저장 + extract, `recall_detail` tool 등록.
- 완료기준: voice client가 최신 CMP를 Realtime instructions에 주입.

### 측정 스토리(발표용 순서)  ※출처: claude3 §8
**토큰 → 비용 → 정확도(+계층형 회복) → 지연 → 오염(MCR)** 순으로 수치 제시. (기존 보유: 55배↓, ~5.8배 비용↓, 8/10)

---

## 3. 채택하지 않은 것 + 이유 (의도적 제외/보류)

| 항목 | 출처 | 결정 | 이유 |
|---|---|---|---|
| **Full graph DB** (Zep/Graphiti 전체, HippoRAG) | 둘 다 | 제외 | 무겁고 MVP 범위 초과, Realtime 지연. **temporal validity·conflict_group·source evidence 개념만 경량 차용** |
| **자율 메모리 에이전트** (MemGPT 완전 self-paging) | 둘 다 | 제외 | 매 turn 자율 paging은 Realtime 지연 위험. → **deterministic route + explicit `recall_detail`** 로 대체 |
| **A-Mem 완전 memory evolution** | 둘 다 | 보류 | 구현 복잡도 > 우선순위. → **keywords/tags/source_ids·reflection 갱신만 경량 차용** |
| **LoCoMo 전체 통합** | codex3 | 제외 | 멀티모달·전체 integration은 scope. → **related work + temporal/update case 영감만** |
| **emotion 캐릭터** | codex3 | 보류 | MVP는 **study/cooking 2개**로 한정(평가 단순·명확). 검증 후 확장 |
| **매 turn heavy extraction** | 둘 다 | 제외 | Realtime 대화감 붕괴. 추출은 **세션 종료 후** |
| **MemoryBank식 접근강화 망각** | claude3 고유 | 보류 | 헤드라인 지표(MCR)에 직접 기여 안 함. 망각 정교화는 차별점이 아님 → 시간 남으면 |
| **RAPTOR 요약 트리** | claude3 고유 | 보류 | 현 `consolidate`로 충분. 트리 구축비용 대비 이득 불확실 |
| **raw_sessions 재검색 fallback** | claude3 고유 | 선택(저우선) | 추출 누락 보완엔 좋으나, 2단 recall_detail 먼저 보고 필요시 |
| **gpt-4o-mini 공정 재측정** | claude2/HANDOFF | 후순위 유지 | QA는 무승부 지표. 헤드라인(MCR) 다음에 |
| **새 MoE / 모델 학습 / "모델이 기억" 주장** | — | 영구 제외 | 방어 불가능한 과장 (claude2 §2.1) |

---

## 4. 지금 바로 할 수 있는 것 (무료·무위험)

**Phase 0(문서·버그) + Phase 1(스키마 DDL·시드)** 는 LLM 비용 0, 위험 0. 승인하면 즉시 착수 가능.
LLM 비용이 드는 **Phase 5(채점)** 는 묶어서 1회, 실행 전 토큰/비용 안내 후 진행.

> 다음 한 가지만 정해주면 시작: **(A) Phase 0+1부터 코드로 착수** / **(B) 계획만 더 다듬기** / **(C) result1.docx 먼저 검토**.
