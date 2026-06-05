# MindMate

MindMate는 OpenAI Realtime API 기반 대화형 companion robot에 장기기억을 붙이는 졸업작품 프로토타입입니다. 현재 프로젝트의 핵심은 "LLM API에 없는 장기기억 기능을 외부 memory layer로 구현하고, study/cooking active character에 맞게 필요한 기억만 골라 주입한다"는 방향입니다.

## Architecture

```text
Raspberry Pi / PC client
  -> wakeword + audio I/O
  -> OpenAI Realtime API session
  -> FastAPI memory server
  -> PostgreSQL + pgvector
```

서버는 대화 원문을 `raw_sessions`에 저장하고, LLM extraction으로 `memory_facts`를 생성합니다. fact는 `scope`, `owner_character_id`, `confidence`, `sensitivity`, `conflict_group_id`, `valid_until`을 갖기 때문에 shared memory와 character-private memory를 나눌 수 있습니다.

## Folders

| Folder | Role |
|---|---|
| `src/` | Realtime 음성 클라이언트, wakeword, audio I/O, session prompt |
| `server/` | FastAPI memory server, PostgreSQL schema, extraction/retrieval logic |
| `server/fixtures/` | 테스트 사용자와 study/cooking character memory seed |
| `eval/` | 장기기억 성능, token/cost, 정확도 비교 실험 |
| `docs/` | 설계 문서, 발표 자료, 분석 자료 |
| `settings/` | PC/Pi 실행 profile |
| `tools/` | wakeword/model/seed 보조 스크립트 |
| `models/` | sherpa-onnx local model assets |

## Database Model

| Table | Purpose |
|---|---|
| `users` | 사용자 프로필, API key, 저장된 memory prompt |
| `raw_sessions` | session transcript와 `character_id` |
| `characters` | MVP character 정의: `study`, `cooking`, 캐릭터별 system prompt와 switch rules |
| `memory_facts` | L1 장기기억 fact, pgvector embedding, 라우팅/망각 필드 |
| `reflections` | 여러 fact에서 만든 상위 insight |
| `policy_decisions` | 추후 MAP(character routing/access policy) 판단 로그 |
| `eval_results` | 발표용 실험 결과 저장 |

## Setup

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
```

`.env`에는 최소한 다음 값을 둡니다.

```text
OPENAI_API_KEY=...
DATABASE_URL=postgresql://mindmate:mindmate@localhost:5432/mindmate
MINDMATE_SERVER_URL=http://localhost:8000
MINDMATE_USER_ID=user_default
MINDMATE_API_KEY=mk_demo_character_memory
MINDMATE_CHARACTER_ID=study
```

PostgreSQL + pgvector 실행:

```powershell
docker compose -f docker-compose.postgres.yml up -d
```

FastAPI 서버 실행:

```powershell
.venv\Scripts\uvicorn server.main:app --reload
# Swagger: http://localhost:8000/docs
```

study/cooking demo memory seed:

```powershell
.venv\Scripts\python tools/seed_character_memory.py --dry-run
.venv\Scripts\python tools/seed_character_memory.py
```

embedding까지 넣어 vector search를 바로 실험하려면:

```powershell
.venv\Scripts\python tools/seed_character_memory.py --embed
```

## Main APIs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | server process health |
| `GET` | `/health/db` | PostgreSQL connection health |
| `POST` | `/users` | 사용자 생성 |
| `GET` | `/users/{user_id}` | 사용자 조회 |
| `POST` | `/users/{user_id}/sessions` | raw session 저장, `character_id` 포함 가능 |
| `GET` | `/users/{user_id}/sessions` | raw session 목록 |
| `POST` | `/users/{user_id}/sessions/{session_id}/extract` | session에서 fact 추출/저장 |
| `POST` | `/users/{user_id}/extract-all` | 전체 session bulk extraction |
| `GET` | `/users/{user_id}/facts` | 저장된 memory fact 조회 |
| `GET` | `/users/{user_id}/facts/search` | embedding 기반 fact 검색 |
| `POST` | `/users/{user_id}/recall-detail` | MAP 필터를 적용한 function calling용 상세 기억 검색 |
| `POST` | `/users/{user_id}/reflect` | reflection 생성 |
| `GET` | `/users/{user_id}/memory-block` | Realtime instructions에 붙일 memory block 생성 |
| `GET` | `/users/{user_id}/characters/{character_id}/memory-pack` | active character 기준 memory pack 생성 |
| `POST` | `/users/{user_id}/rebuild-prompt` | 저장된 memory prompt 재생성 |

인증이 필요한 API에는 `X-API-Key` header를 붙입니다.

## Current Development Direction

1. MongoDB가 아니라 PostgreSQL + pgvector를 기준 저장소로 사용합니다. 근거는 structured schema, pgvector search, SQL aggregation, 평가 로그 관리가 한 저장소에서 가능하기 때문입니다.
2. MVP character는 `study`와 `cooking`입니다. shared memory는 공통으로 쓰고, domain-specific memory는 `owner_character_id`로 분리합니다.
3. 캐릭터별 프롬프트는 `characters.system_prompt`와 `characters.switch_rules`에 저장하고, session 시작 시 `/characters/{character_id}/memory-pack` 결과에 함께 실어 Realtime instructions에 붙입니다.
4. 다음 구현 단계는 character-route 평가와 MCR 측정입니다. 목표는 active character가 필요한 기억만 받도록 해 token/cost/latency를 줄이고, 다른 character의 private memory가 섞이는 오염을 줄이는 것입니다.

## Client

```powershell
# PC
set MINDMATE_PROFILE=pc
.venv\Scripts\python src/main.py

# Raspberry Pi
MINDMATE_PROFILE=pi python src/main.py
```

Windows에서 서버와 클라이언트를 한 번에 띄우려면:

```powershell
start_mindmate.cmd
```

## References In This Repo

- [codex3.md](codex3.md): 장기기억 구현 방향, 평가 설계, 발표 논리
- [next.md](next.md): 단계별 작업 순서
- [server/README.md](server/README.md): memory server 상세
- [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md): 프로젝트 구조
