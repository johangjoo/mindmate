# Server

MindMate memory server는 FastAPI + PostgreSQL + pgvector 기반 장기기억 레이어입니다. 목표는 Realtime 대화 session에서 나온 원문을 저장하고, 장기적으로 유지할 fact를 추출한 뒤, active character에 맞는 memory만 prompt에 넣을 수 있게 만드는 것입니다.

## Role

서버는 네 가지 일을 맡습니다.

1. 사용자 프로필과 API key를 관리합니다.
2. Realtime session transcript를 `raw_sessions`에 저장합니다.
3. OpenAI extraction으로 `memory_facts`를 만들고 embedding을 저장합니다.
4. Realtime instructions에 붙일 memory block을 생성합니다.

현재 MVP character는 `study`와 `cooking`입니다. session 저장 시 `character_id`를 넘기면 extraction prompt가 active character를 알고 shared/private memory를 분류할 수 있습니다.

## Schema

| Table | Description |
|---|---|
| `users` | 사용자 프로필, API key |
| `raw_sessions` | session 원문, transcript JSONB, `character_id` |
| `characters` | character 정의, 허용/차단 domain, tone |
| `memory_facts` | 추출된 장기기억 fact, embedding, 라우팅/망각 metadata |
| `future_tasks` | 미래 일정, 날짜/시각/시간대, 출처 발화, 알람 준비 상태 |
| `user_memory_sections` | shared 및 캐릭터별 압축 기억 섹션 캐시 |
| `reflections` | 여러 fact에서 합성한 상위 insight |
| `policy_decisions` | 추후 MAP/character-route 판단 로그 |
| `eval_results` | 실험 결과 로그 |

`memory_facts`의 핵심 필드는 다음과 같습니다.

| Field | Meaning |
|---|---|
| `scope` | `shared`, `character_private`, `blocked` |
| `owner_character_id` | private memory를 소유한 character, 예: `study`, `cooking` |
| `summary_for_prompt` | Realtime prompt에 넣기 위한 짧은 표현 |
| `valid_until` | 만료된 fact를 제외하기 위한 망각축 |
| `validity_status` | `current`, `outdated`, `uncertain` |
| `confidence` | extraction 신뢰도 |
| `sensitivity` | 민감도 |
| `conflict_group_id` | update/conflict 비교용 주제 id |

`characters`에는 YSI 브랜치의 캐릭터 지시문을 현재 명명에 맞춰 저장합니다. `chef`는 `cooking`으로 매핑했습니다.

| Field | Meaning |
|---|---|
| `system_prompt` | 캐릭터 역할, 답변 라벨, 도메인별 행동 원칙 |
| `switch_rules` | `switch_character` function calling을 언제 호출할지에 대한 전환 규칙 |

## Run

프로젝트 루트에서 실행합니다.

```powershell
docker compose -f docker-compose.postgres.yml up -d
.venv\Scripts\uvicorn server.main:app --reload
```

Swagger UI:

```text
http://localhost:8000/docs
```

DB health:

```powershell
curl http://localhost:8000/health/db
```

## Seed Study/Cooking Memory

DB에 character-aware demo memory를 넣습니다.

```powershell
.venv\Scripts\python tools/seed_character_memory.py --dry-run
.venv\Scripts\python tools/seed_character_memory.py
```

기본 계정:

```text
user_id: user_default
api_key: mk_demo_character_memory
```

vector search까지 바로 실험하려면 OpenAI key 설정 후 `--embed`를 추가합니다.

```powershell
.venv\Scripts\python tools/seed_character_memory.py --embed
```

## Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | process health |
| `GET` | `/health/db` | PostgreSQL health |
| `POST` | `/users` | user profile 생성 |
| `POST` | `/users/import-test-file` | `server/fixtures/test_user.json` 기반 user 생성 |
| `GET` | `/users` | user 목록 |
| `GET` | `/users/{user_id}` | user 조회 |
| `POST` | `/users/{user_id}/sessions` | raw session 저장, `character_id` 포함 가능 |
| `GET` | `/users/{user_id}/sessions` | session 목록 |
| `POST` | `/users/{user_id}/sessions/{session_id}/extract` | 단일 session fact 추출/저장 |
| `GET` | `/users/{user_id}/future-tasks` | 미완료 일정. task_date, ready_only, character_id, limit 필터 |
| `POST` | `/users/{user_id}/extract-all` | 전체 session bulk fact 추출 |
| `GET` | `/users/{user_id}/facts` | memory fact 조회 |
| `GET` | `/users/{user_id}/facts/search` | embedding 기반 fact 검색 |
| `DELETE` | `/users/{user_id}/facts/{memory_id}` | fact 1건 영구 삭제 + 영향 섹션 캐시 재구성 |
| `POST` | `/users/{user_id}/recall-detail` | MAP 필터를 적용한 function calling용 상세 기억 검색 |
| `POST` | `/users/{user_id}/reflect` | reflection 생성 |
| `GET` | `/users/{user_id}/reflections` | reflection 조회 |
| `GET` | `/users/{user_id}/reflections/search` | reflection 검색 |
| `GET` | `/users/{user_id}/memory-block` | Realtime instructions용 memory block 생성 |
| `GET` | `/users/{user_id}/characters/{character_id}/memory-pack` | active character용 memory pack 생성 |

인증이 필요한 endpoint는 `X-API-Key` header를 사용합니다.

## Implementation Files

| File | Role |
|---|---|
| `server/main.py` | FastAPI routes |
| `server/schemas.py` | Pydantic request/response models |
| `server/database.py` | PostgreSQL pool, schema bootstrap |
| `server/schema.sql` | idempotent SQL schema |
| `server/migrations/001_future_tasks.sql` | 기존 데이터 변경 없이 미래 일정 테이블·인덱스 추가 |
| `server/future_tasks.py` | 일정 추출 규칙·시각/출처 검증·저장·조회 |
| `server/memory.py` | extraction, embedding, storage, retrieval, memory block |
| `server/fixtures/character_memory_seed.json` | study/cooking seed memory |

## Current Implementation and Next Work

- 단일 세션 `/extract`는 같은 LLM 요청에서 facts와 future_tasks를 추출하고 같은 트랜잭션에 저장한다. 장기기억에서 제외하는 일회성 미래 계획도 별도 일정으로 남길 수 있다.
- `due_date`/`due_time`은 날짜·시각을 보존하고, `scheduled_at`은 시간대가 있는 알람 기준 시각이다. 기본 시간대는 `MINDMATE_TIMEZONE=Asia/Seoul`. `time_precision`은 unspecified/date/hour/minute이며 시각 미정은 자정으로 채우지 않는다.
- `GET /users/{user_id}/future-tasks?ready_only=true`는 날짜·시각이 확정된 pending 행을 반환한다. 미처리된 지난 일정도 포함하므로 실행기가 만기·중복 전달 정책을 적용해야 한다. 필터 없는 조회는 시각 미정 행도 반환한다.
- 저장 시점은 기존과 동일하게 세션 종료/캐릭터 전환 후 추출할 때다. 실시간 저장 함수, 알람 재생, 반복 일정 확장, 다른 세션에서의 일정 변경·취소 연결은 아직 없다. 같은 세션·원문 구절·일정 시각 재추출은 upsert하며 completed/cancelled 상태를 되돌리지 않는다.
- `/extract-all`은 기존 facts 재구성 전용이며 future_tasks를 생성하거나 지우지 않는다. 기존 세션도 자동 소급 처리하지 않는다.
- 서버 시작 시 schema.sql 뒤 `server/migrations/*.sql`을 적용한다. 미래 일정 테이블만 추가하려면 DB에서 `server/migrations/001_future_tasks.sql`만 실행한다. 기존 schema.sql에는 다른 backfill/drop도 있으므로 단순 조회용으로 실행하지 않는다.
- 검증(2026-09-27): 격리 PostgreSQL 테스트 포함 49개 통과, 합성 대화 1건의 실제 LLM 추출 확인, 실행 중인 로컬 서버와 기존 외부 접속 주소의 인증 조회 확인. 사용자 원문을 재추출하거나 테스트 일정을 사용자 DB에 넣지 않았다.

- `server/character_memory.py`의 memory-pack 및 shared/private 섹션 조립은 구현되어 있다.
- `server/memory_policy.py`, `server/memory_lifecycle.py`에서 접근 및 수명주기 정책을 적용한다.
- 다음 연구 방향은 사용자 선호와 최근 거절 상태를 활용한 선제 대화이며, 독립된 대화 개시 API는 아직 없다.
- 현재 구조와 알려진 한계는 [기억 시스템 작업 인계](../docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md), 접속 경로는 [프로젝트 운영 안내](../docs/전체발표/2026-09-21_프로젝트운영_서버와저장소안내.md)를 확인한다.


## 기억 저장 모델 (2026-10-28)

일반 세션 저장은 `gpt-5.4-mini-2026-03-17`, 매 세션 정리(P1), medium 추론을 사용한다.
`.env`의 `MINDMATE_EXTRACTION_MODEL`, `MINDMATE_MEMORY_REASONING_EFFORT`,
`MINDMATE_MEMORY_MAX_OUTPUT_TOKENS`로 설정한다. 기본 출력 상한100000은 추론을 포함하며 실제 사용량만 과금된다.
mini 전용 프롬프트는 `server/prompts/`에 있다. 요청 실패·출력 잘림·잘못된 갱신 대상은 저장 오류이며
기존 기억을 임의로 추가/갱신하지 않는다. 원문은 별도 요청으로 먼저 저장된다. 자동 재시도 큐는 없다.
수동 전체 추출·reflection 등은 `MINDMATE_MEMORY_MAINTENANCE_MODEL=gpt-5.5` 유지.
`GET /health/memory`로 현재 프로세스의 설정을 확인한다. `.env`만 바꿨으면 서버를 재시작한다.
기존5.5로 복구하려면 `MINDMATE_EXTRACTION_MODEL=gpt-5.5`로 변경 후 재시작한다.
상세 검증·제약은 `docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md` 참조.
