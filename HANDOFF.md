# MindMate 작업 인계 문서 (HANDOFF)

> 다음 세션의 Claude Code가 읽고 바로 이어서 작업하기 위한 문서.
> 최종 갱신: 2026-05-31 / 마지막 커밋: `cceaae3` (브랜치 `JHJ`, origin push 완료).
> 프로젝트 가이드는 `CLAUDE.md`, 로드맵 원본은 `docs/` 참조.

---

## 0. 한 줄 요약

MindMate를 "캐릭터 특화 도메인 장기기억 AI"로 피벗 중. MongoDB → **PostgreSQL+pgvector**로
교체 완료. 논문(Mem0 / A-Mem / Generative Agents) 기반 **추출 → 임베딩 → 정제/압축 → 망각 →
reflection → 프롬프트 적재** 파이프라인 구현·검증까지 끝났고, 지금은 **평가·비교 단계**.
원조 Mem0와 비교 실험까지 완료. 다음은 **계층형 메모리(2단 검색)** 와 **음성 클라이언트 재배선**.

---

## 1. 아키텍처 (현재)

```
src/        음성 클라이언트 (Realtime). ⚠️ 옛 Mongo 엔드포인트 호출 중 → 현재 끊김(재배선 필요)
server/     메모리 서버 (FastAPI + PostgreSQL/pgvector)  ← 핵심, 완성도 높음
eval/       평가·비교 하네스 (T1~T4 + quiz_runner + mem0_runner)
data/       LongMemEval/LoCoMo 데이터셋 (gitignored, 다운로드됨)
docs/       설계 문서들
```

### DB 테이블 (`server/schema.sql`)
- `users` — 프로필 + `api_key` + **`memory_prompt`(최종 압축 프롬프트 캐시)**
- `raw_sessions` (L0) — 원본 세션 (transcript JSONB + raw_text)
- `memory_facts` (L1) — 추출 사실 (embedding VECTOR(1536), importance, event_time, **valid_until=망각축**)
- `reflections` (L3) — 상위 통찰 (source_memory_ids, embedding)
- `eval_results` — T1/T2/T3 실험 로그

### 핵심 모듈 `server/memory.py`
- WRITE: `extract_facts`(세션 1개), `extract_facts_bulk`(전체 1회=저비용), `decide_update`(ADD/UPDATE/NOOP/CONFLICT), `store_facts`
- READ: `retrieve`(코사인), `retrieve_ranked`(relevance·recency·importance 가중), 만료 fact 자동 제외
- 정제: `consolidate_facts`(중복→최신·습관→일반화, 숫자/고유명사 불변)
- 합성: `reflect`, `retrieve_reflections`
- 프롬프트: `build_memory_block`(consolidate 옵션, m_facts 제한 없음), `rebuild_and_store_memory_prompt`

### 주요 엔드포인트 (`server/main.py`)
- 인증: `X-API-Key` 헤더 + path user_id (require_api_key). Swagger Authorize 지원.
- 세션: `POST/GET /users/{id}/sessions`
- 추출: `POST /users/{id}/sessions/{sid}/extract`(세션별) · **`POST /users/{id}/extract-all`(전체 1회, 권장·저비용)**
- 사실: `GET /users/{id}/facts`(`include_expired`), `GET /users/{id}/facts/search`(`ranking=weighted|relevance`)
- reflection: `POST /reflect`, `GET /reflections`, `GET /reflections/search`
- 프롬프트: `GET /users/{id}/memory-block`, `GET /users/{id}/memory-prompt`(저장본 꺼내기), `POST /users/{id}/rebuild-prompt`(`consolidate=true`)

---

## 2. 완료된 것 (체크리스트)

- [x] MongoDB → PostgreSQL+pgvector 전환 (스키마·서버·docker compose)
- [x] WRITE (Mem0식 추출 + 임베딩 + 적재)
- [x] READ (코사인 + Generative Agents 가중 검색)
- [x] 망각/갱신 (`valid_until` + ADD/UPDATE/NOOP/CONFLICT) — "서울→부산 이사" 검증
- [x] Reflection (상위 통찰 합성·검색)
- [x] memory_prompt DB 캐시 (extract마다 자동 재조립)
- [x] extract-all (전체 1회 추출, 저비용) + 추출 프롬프트 품질 개선(AI계산값·옛값·중복 제외)
- [x] consolidate (LLM 정제 압축)
- [x] 평가 하네스 T1/T2/T3/T4 + quiz_runner(멀티턴, 부분점수, 토큰/캐시 측정)
- [x] 원조 Mem0와 3-way 비교 실험
- [x] 외부 접속 (Cloudflare 도메인, 서버 켜져있을 때)
- [x] pgAdmin 설치 (DB GUI)
- [x] 발표용 .docx 생성

---

## 3. 핵심 실험 결과 (발표용 — 외우고 있을 것)

데이터: **LongMemEval-S 항목 852ce960** (39세션, knowledge-update) → `test2`에 적재.
자체 퀴즈 10문항(`data/lme_pick/852ce960_quiz.json`), 채점 = LLM-as-judge 부분점수(0~1).

| | T2 (원문 전부) | T3 (우리 압축본) | Mem0 (원조, gpt-4o-mini) |
|---|---|---|---|
| 점수 | 10/10 (100%) | **8/10 (80%)** | 10/10 (100%) |
| 첫 프롬프트 토큰 | 102,899 | **1,878** (≈55배↓) | — (검색형) |
| 질문당 토큰 | ~10만(캐시 후 ~750) | ~1,900 | ~635 |
| 저장 단위 | — | 33 facts | 276 파편 |

**해석(중요)**:
- T3가 놓친 2문항 = q03(집값 $325,000)·q04(TV 55인치). 압축 시 **단편 수치 누락**.
- 우리가 버린 것 대부분은 **버려야 할 잡음**(AI 계산값·옛값 $350k·중복) → 정제이지 손실 아님.
- Mem0는 QA 정확도 높지만 **통찰 없음 + 옛값/계산잡음 안 지움 + 질문 있어야 작동**(먼저 말 못 검).
- 우리는 통찰·망각·정제로 **대화 동반자**에 적합. 단 단편 디테일 손실 → 계층형으로 보완.

결과 파일: `eval/results/852ce960_*.{md,json}`, 발표 docx `eval/results/MindMate_장기기억_실험결과.docx`.

---

## 4. 다음에 할 일 (우선순위)

1. **계층형 메모리 2단 구현** (`docs/hierarchical_memory_design.md`)
   - 1단=memory_prompt(평소), 2단=`/facts/search`(세부 필요시). Realtime `recall_detail` function tool로 연결.
   - 부품 다 있음 → 연결만. 구현 후 quiz_runner로 q03·q04 회복(8/10→10/10?) 정량 확인.
2. **공정 3-way 재측정** — 우리 시스템도 gpt-4o-mini로 맞춰 Mem0와 동일 모델 비교 (현재 우리=gpt-5.5).
3. **"세션 시작 데모"** — 질문 없이 "안녕 나 왔어"만 줬을 때 첫 인사 비교(우리=통찰 기반 챙김 vs
   Mem0=검색할 게 없음). 대화 품질 우위를 정성적으로 증명. → 발표에 강력.
4. **음성 클라이언트 재배선** — `src/memory_server_client.py`가 옛 Mongo 엔드포인트
   (`/ingest-text`·`/context`·`/organize-now`) 호출 중 → 새 엔드포인트(`/memory-prompt`·`/sessions`)로 교체.
   세션 시작 시 memory-prompt 주입, 종료 시 sessions 적재 + extract.
5. **발표 PPTX** (현재 docx만 있음).

---

## 5. 반드시 고려할 것 (함정·제약)

- **OpenAI 비용/quota**: 사용자가 비용에 민감. 대량 작업 전 비용 안내하고 확인받을 것.
  특히 T2 채점은 질문당 ~10만 토큰. extract-all(1회)이 세션별 extract(39회)보다 훨씬 쌈.
- **번역·대량 LLM 작업**: OpenAI 쓰지 말 것. 사용자가 외부 LLM(ChatGPT 등)으로 직접 처리한
  결과를 받아 적재. (사용자 명시 요청)
- **gpt-5.5 제약**: reasoning 계열이라 `temperature`·`max_tokens` 미지원. 코드에서 빼야 함.
  **Mem0는 gpt-5.5 비호환**(내부 max_tokens 전송) → Mem0 실험은 gpt-4o-mini 사용.
- **서버 운영(Windows)**: uvicorn `--reload`는 좀비 소켓 유발 → `--reload` 없이 실행.
  8000 포트 좀비 생기면 8001로 우회(완전 정리는 재부팅). cloudflared 도메인은 8000을 가리킴.
- **Docker**: "Inference manager" 오류 다이얼로그는 엔진과 무관(`EnableDockerAI=false`로 꺼둠).
  Postgres 컨테이너 `mindmate-pg`만 필요.
- **LongMemEval 구조**: 항목 1개 = 한 가상인물 + 질문 1개. 통계 내려면 user_id=question_id로
  격리(`eval/runner.py`). 한 인물 다중질문은 자체 퀴즈(`quiz_runner.py`).
- **콘솔 인코딩**: Windows 콘솔 cp949라 한글/이모지 출력 깨짐 → `PYTHONIOENCODING=utf-8` 붙일 것.

---

## 6. 재현·실행 명령 모음

```bash
# DB 띄우기
docker compose -f docker-compose.postgres.yml up -d

# 서버 (reload 없이!)
.venv/Scripts/python.exe -m uvicorn server.main:app --host 0.0.0.0 --port 8000

# 한 인물 다중질문 채점 (T2 vs T3, 멀티턴+토큰+캐시)
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m eval.quiz_runner \
  --quiz data/lme_pick/852ce960_quiz.json --user test2 --tests T2,T3

# Mem0 비교 (gpt-4o-mini)
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m eval.mem0_runner \
  --quiz data/lme_pick/852ce960_quiz.json --user test2

# 전체 세션 일괄 추출(저비용) + consolidate 프롬프트
# POST /users/test2/extract-all?reset=true  →  POST /users/test2/rebuild-prompt?consolidate=true

# 결과는 eval/results/ 에 md+json 자동 저장
```

테스트 유저: `johangjoo`(조항주) / `test1`(김민수) / `test2`(이서연·영어 852ce960) /
`test3`(박지훈·한국어 번역본). api_key는 `SELECT user_id, api_key FROM users;`로 조회.
