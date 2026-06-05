# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **이어서 작업할 때**: 최신 진행상황·다음 할 일·함정은 항상 **`HANDOFF.md`** 를 먼저 읽을 것.
> 이 파일(CLAUDE.md)은 구조 가이드, HANDOFF.md는 현재 상태/다음 단계 트래커다.

## Project Overview

**Mindmate** is a local voice AI companion for Korean-speaking users, being pivoted into a
**"character-specialized long-term-memory AI"**. Two components:

1. **Voice Client** (`src/`) — Runs on a device (PC or Raspberry Pi), detects a wake word, then streams audio to/from OpenAI's Realtime API. ⚠️ Currently **disconnected from the server**: still calls the removed MongoDB endpoints (needs re-wiring — see HANDOFF.md).
2. **Memory Server** (`server/`) — FastAPI + PostgreSQL/pgvector backend for long-term memory. Implements a paper-based (Mem0 / A-Mem / Generative Agents) **extract → embed → consolidate → forget → reflect → prompt** pipeline. This is the mature, high-completion part.
3. **Eval Harness** (`eval/`) — T1~T4 comparison harness + `quiz_runner` (multi-turn, partial-credit, token/cache measurement) + `mem0_runner` (3-way comparison vs. original Mem0).

## Environment Setup

Copy `.env.example` to `.env` and fill in required values:
```
OPENAI_API_KEY=...
MINDMATE_PROFILE=pc       # or "pi" for Raspberry Pi
MINDMATE_USER_ID=...
DATABASE_URL=postgresql://mindmate:mindmate@localhost:5432/mindmate
```

Server-side memory tuning (optional, have defaults):
- `MINDMATE_EXTRACTION_MODEL` (default `gpt-5.5`), `MINDMATE_EMBEDDING_MODEL` (default `text-embedding-3-small`, 1536-dim → must match `VECTOR(1536)`)
- Ranking weights: `MINDMATE_W_RELEVANCE` / `MINDMATE_W_RECENCY` / `MINDMATE_W_IMPORTANCE`, `MINDMATE_RECENCY_DECAY`

Install Python dependencies:
```bash
pip install -r requirements.txt
```

## Running the Project

**Start PostgreSQL + pgvector (Docker):**
```bash
docker compose -f docker-compose.postgres.yml up -d
# schema.sql is applied automatically on first container init.
# Only the `mindmate-pg` container is needed.
```

**Start FastAPI server (⚠️ no `--reload` on Windows):**
```bash
# --reload causes zombie sockets on Windows. Run WITHOUT it:
.venv/Scripts/python.exe -m uvicorn server.main:app --host 0.0.0.0 --port 8000
# Applies server/schema.sql on startup (idempotent). Swagger UI: http://127.0.0.1:8000/docs
# If port 8000 has a zombie socket, fall back to 8001 (full cleanup = reboot).
```

**Start voice client:**
```bash
cd src
MINDMATE_PROFILE=pc python main.py
```

**One-command startup (Windows):**
```
start_mindmate.cmd
```

## Testing & Debugging

No unit-test suite. Two layers of tooling:

**Hardware/setup scripts (`scripts/`):**
```bash
python scripts/list_audio_devices.py       # find audio device names for profiles
python scripts/test_wakeword.py            # test wakeword detection standalone
python scripts/check_pi_ready.py           # validate Raspberry Pi setup
```

**Memory eval harness (`eval/`):** — prefix with `PYTHONIOENCODING=utf-8` (Windows cp949 mangles Korean/emoji)
```bash
# One-character multi-question grading (T2 raw vs T3 our compressed): multi-turn + tokens + cache
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m eval.quiz_runner \
  --quiz data/lme_pick/852ce960_quiz.json --user test2 --tests T2,T3
# 3-way comparison vs original Mem0 (Mem0 must use gpt-4o-mini — it is NOT gpt-5.5 compatible)
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m eval.mem0_runner \
  --quiz data/lme_pick/852ce960_quiz.json --user test2
# Results auto-saved to eval/results/ as md + json
```

Use Swagger UI (`/docs`) to test server endpoints manually. Auth: `X-API-Key` header + path `user_id`
(Swagger "Authorize" supported). Look up keys with `SELECT user_id, api_key FROM users;`.
Load a demo user with `POST /users/import-test-file`.

## Architecture

### Client Flow (`src/`)

```
main.py
 └─ load_config() from config.py          # merges .env + profile JSON
 └─ create_wakeword_detector()            # factory: openWakeWord or Porcupine
 └─ on wake phrase detected:
      RealtimeClient  ←→  OpenAI Realtime WebSocket (wss://api.openai.com/v1/realtime)
      SoundDeviceAudioIO  ←→  microphone / speaker
      run_console_session()
           └─ MemoryServerClient (background HTTP to server)  ⚠️ calls removed endpoints
```

Key client modules:
- `config.py` — loads `.env` + `settings/assistant_profile.{MINDMATE_PROFILE}.json`, returns `AppConfig`
- `realtime_client.py` — WebSocket wrapper for OpenAI Realtime API; sends PCM16 audio chunks at 24000 Hz
- `console_session.py` — event loop; handles speech events, transcription, barge-in, idle timeout, `/sleep` / `/exit` commands
- `memory_server_client.py` — ⚠️ **STALE**: still calls the removed MongoDB endpoints (`/context`, `/organize-now`, `/ingest-text`). Needs re-wiring to the new endpoints (`/memory-prompt` on session start, `/sessions` + `/extract-all` on session end). See HANDOFF.md item 4 and `docs/realtime_memory_injection_plan.md`.
- `audio/sounddevice_io.py` — cross-platform audio I/O; device lookup via `audio/device_resolver.py`
- `wakeword/factory.py` — selects openWakeWord or Porcupine detector based on profile config

### Server (`server/`) — core, high completion

- `main.py` — FastAPI routes (auth via `require_api_key`: `X-API-Key` + path `user_id`).
- `database.py` — `psycopg` (psycopg3) + `psycopg_pool.ConnectionPool` with `pgvector` registered per connection. `ensure_schema()` runs `schema.sql` on startup (idempotent); `get_conn()` lends a pooled connection (default `dict_row`)
- `memory.py` — the full pipeline:
  - **WRITE**: `extract_facts()` (one session), `extract_facts_bulk()` (all sessions in one cheap call), `decide_update()` (Mem0-style ADD/UPDATE/NOOP/CONFLICT), `store_facts()` (embed + insert)
  - **READ**: `retrieve()` (cosine top-k), `retrieve_ranked()` (Generative-Agents-style relevance·recency·importance weighted re-rank); expired facts (`valid_until`) auto-excluded
  - **CONSOLIDATE**: `consolidate_facts()` (dedup → keep latest, habits → generalize; numbers/proper-nouns kept verbatim)
  - **REFLECT**: `reflect()`, `retrieve_reflections()` (higher-level insights)
  - **PROMPT**: `build_memory_block()`, `rebuild_and_store_memory_prompt()` (cached compressed prompt)
  - Helpers: `embed()`, `get_client()`
- `schema.sql` — single source of truth for the DB schema (also mounted into the Docker init dir)
- `schemas.py` — Pydantic models for request/response bodies

**Tables (see `server/schema.sql`):**
| Table | Layer | Purpose |
|---|---|---|
| `users` | — | user profile (`user_id` PK, persona, `api_key`, `memory_prompt` 최종 압축 프롬프트 캐시, …) |
| `raw_sessions` | L0 | raw conversation sessions (`transcript` JSONB + `raw_text`) |
| `memory_facts` | L1 | extracted facts: `embedding VECTOR(1536)`, `importance`, `event_time`, `valid_until` (forgetting axis), HNSW index |
| `reflections` | L3 | higher-level insights (`source_memory_ids`, `embedding`) |
| `eval_results` | — | T1/T2/T3 experiment logging |

`memory_facts`/`raw_sessions` use plain `TEXT` `user_id` (no FK to `users`) so the eval harness can key by `question_id`. Only `memory_facts.source_session_id → raw_sessions(session_id)` is a FK.

**Endpoints (`server/main.py`):**
- Health: `GET /health`, `GET /health/db`
- Users: `POST/GET /users`, `GET /users/{id}`, `POST /users/import-test-file`
- Sessions: `POST/GET /users/{id}/sessions`
- Extract: `POST /users/{id}/sessions/{sid}/extract` (per-session) · **`POST /users/{id}/extract-all`** (all sessions in one call — preferred, cheaper)
- Facts: `GET /users/{id}/facts` (`include_expired`), `GET /users/{id}/facts/search` (`ranking=weighted` Gen-Agents relevance·recency·importance, or `ranking=relevance` cosine)
- Reflection: `POST /users/{id}/reflect`, `GET /users/{id}/reflections`, `GET /users/{id}/reflections/search`
- Prompt: `GET /users/{id}/memory-block`, `GET /users/{id}/memory-prompt` (read cached), `POST /users/{id}/rebuild-prompt` (`consolidate=true`)

**Status:** WRITE / READ / forgetting+update / reflection / consolidate / cached memory-prompt / eval harness are **all implemented and validated** (incl. a 3-way comparison vs. original Mem0). The old MongoDB date-text model (`interactions`/`diaries`/`tasks`/`emotion_analyses`, `/ingest-text`, `/organize-now`, `/context`) has been removed. **Remaining work** (see HANDOFF.md §4): (1) hierarchical 2-stage memory + Realtime `recall_detail` function tool, (2) fair gpt-4o-mini 3-way re-measurement, (3) "session-start" qualitative demo, (4) re-wire the voice client to the new endpoints, (5) presentation PPTX.

### Eval / Docs

- `eval/` — `runner.py` (per-question isolation for stats), `quiz_runner.py` (one-character multi-question, partial credit), `mem0_runner.py` (original Mem0 comparison), `judge.py` (LLM-as-judge), `report.py`, `results/`
- `docs/` — design docs: `hierarchical_memory_design.md`, `realtime_memory_injection_plan.md`, `server_guide.md`, `PROJECT_STRUCTURE.md`, plus RAG paper notes and presentation assets

### Profile System (`settings/`)

Hardware profiles are JSON files loaded by `config.py`:
- `settings/assistant_profile.json` — defaults
- `settings/assistant_profile.pc.json` — PC overrides
- `settings/assistant_profile.pi.json` — Raspberry Pi overrides

Profiles specify audio device names, wakeword engine, wake phrases, sample rate, assistant persona/instructions, and language (`ko`). Custom wakeword ONNX models live in `models/wakewords/`.

## Gotchas / Constraints (반드시 고려)

- **OpenAI 비용/quota**: 사용자가 비용에 민감. 대량 LLM 작업 전 비용 안내·확인. `extract-all`(1회)이 세션별 `extract`(N회)보다 훨씬 쌈. T2 채점은 질문당 ~10만 토큰.
- **번역·대량 LLM 작업은 OpenAI 쓰지 말 것** — 사용자가 외부 LLM(ChatGPT 등)으로 직접 처리한 결과를 받아 적재. (사용자 명시 요청)
- **gpt-5.5 제약**: reasoning 계열 → `temperature`·`max_tokens` 미지원(코드에서 빼야 함). **Mem0는 gpt-5.5 비호환**(내부 max_tokens 전송) → Mem0 실험은 gpt-4o-mini 사용.
- **Windows 운영**: uvicorn `--reload` 금지(좀비 소켓). 8000 좀비 시 8001 우회. cloudflared 도메인은 8000을 가리킴.
- **콘솔 인코딩**: Windows cp949 → 한글/이모지 깨짐. `PYTHONIOENCODING=utf-8` 붙일 것.

# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
