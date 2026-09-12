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
| `POST` | `/users/{user_id}/extract-all` | 전체 session bulk fact 추출 |
| `GET` | `/users/{user_id}/facts` | memory fact 조회 |
| `GET` | `/users/{user_id}/facts/search` | embedding 기반 fact 검색 |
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
| `server/memory.py` | extraction, embedding, storage, retrieval, memory block |
| `server/fixtures/character_memory_seed.json` | study/cooking seed memory |

## Current Implementation and Next Work

- `server/character_memory.py`의 memory-pack 및 shared/private 섹션 조립은 구현되어 있다.
- `server/memory_policy.py`, `server/memory_lifecycle.py`에서 접근 및 수명주기 정책을 적용한다.
- 다음 연구 방향은 사용자 선호와 최근 거절 상태를 활용한 선제 대화이며, 독립된 대화 개시 API는 아직 없다.
- 현재 경로와 운영 안내는 `docs/ENDPOINTS.md`, `HANDOFF.md`를 함께 확인한다.
