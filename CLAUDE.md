# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Mindmate** is a local voice AI companion system for Korean-speaking users. It consists of two components:

1. **Voice Client** (`src/`) — Runs on a device (PC or Raspberry Pi), detects a wake word, then streams audio to/from OpenAI's Realtime API.
2. **Memory Server** (`server/`) — FastAPI + PostgreSQL/pgvector backend for long-term memory. Stores user profiles, raw conversation sessions, and extracted memory facts (with embeddings). Being built toward a paper-based (Mem0 / A-Mem / Generative Agents) extract → embed → retrieve → prompt pipeline.

## Environment Setup

Copy `.env.example` to `.env` and fill in required values:
```
OPENAI_API_KEY=...
MINDMATE_PROFILE=pc       # or "pi" for Raspberry Pi
MINDMATE_USER_ID=...
DATABASE_URL=postgresql://mindmate:mindmate@localhost:5432/mindmate
```

Install Python dependencies:
```bash
pip install -r requirements.txt
```

## Running the Project

**Start PostgreSQL + pgvector (Docker):**
```bash
docker compose -f docker-compose.postgres.yml up -d
# schema.sql is applied automatically on first container init
```

**Start FastAPI server:**
```bash
python -m uvicorn server.main:app --reload
# Applies server/schema.sql on startup (idempotent), then serves
# Swagger UI: http://127.0.0.1:8000/docs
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

No automated test suite. Use these scripts in `scripts/`:

```bash
python scripts/list_audio_devices.py       # find audio device names for profiles
python scripts/test_wakeword.py            # test wakeword detection standalone
python scripts/check_pi_ready.py           # validate Raspberry Pi setup
```

Use Swagger UI (`/docs`) to test server endpoints manually. Load a demo user with `POST /users/import-test-file`.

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
           └─ MemoryServerClient (background HTTP POST to server)
```

Key client modules:
- `config.py` — loads `.env` + `settings/assistant_profile.{MINDMATE_PROFILE}.json`, returns `AppConfig`
- `realtime_client.py` — WebSocket wrapper for OpenAI Realtime API; sends PCM16 audio chunks at 24000 Hz
- `console_session.py` — event loop; handles speech events, transcription, barge-in, idle timeout, `/sleep` / `/exit` commands
- `memory_server_client.py` — fire-and-forget async HTTP client; POSTs transcripts to `POST /users/{user_id}/ingest-text`
- `audio/sounddevice_io.py` — cross-platform audio I/O; device lookup via `audio/device_resolver.py`
- `wakeword/factory.py` — selects openWakeWord or Porcupine detector based on profile config

### Server (`server/`)

- `main.py` — FastAPI routes: health, users, sessions (raw_sessions), memory (memory_facts: list / extract / vector search)
- `database.py` — `psycopg` (psycopg3) + `psycopg_pool.ConnectionPool` with `pgvector` registered per connection. `ensure_schema()` runs `schema.sql` on startup (idempotent); `get_conn()` lends a pooled connection (default `dict_row`)
- `memory.py` — WRITE/READ pipeline: `embed()`, `extract_facts()` (Mem0-style LLM extraction), `store_facts()` (embed + insert), `retrieve()` (cosine top-k), `retrieve_ranked()` (Generative-Agents-style relevance·recency·importance weighted re-rank over a candidate pool). Models via env: `MINDMATE_EXTRACTION_MODEL` (default `gpt-5.5`), `MINDMATE_EMBEDDING_MODEL` (default `text-embedding-3-small`, 1536-dim → must match `VECTOR(1536)`); ranking weights via `MINDMATE_W_RELEVANCE/W_RECENCY/W_IMPORTANCE` and `MINDMATE_RECENCY_DECAY`
- `schema.sql` — single source of truth for the DB schema (also mounted into the Docker init dir)
- `schemas.py` — Pydantic models for request/response bodies

**Tables (see `server/schema.sql`):**
| Table | Layer | Purpose |
|---|---|---|
| `users` | — | user profile (`user_id` PK, persona, api_key, `memory_prompt` 최종 메모리 프롬프트 캐시, …) |
| `raw_sessions` | L0 | raw conversation sessions (`transcript` JSONB + `raw_text`) |
| `memory_facts` | L1 | extracted facts with `embedding VECTOR(1536)`, `importance`, `valid_until`, HNSW index |
| `reflections` | L3 | higher-level reflections (filled by a later phase) |
| `eval_results` | — | T1/T2/T3 experiment logging |

`memory_facts`/`raw_sessions` use plain `TEXT` `user_id` (no FK to `users`) so the experiment harness can key by `question_id`. Only `memory_facts.source_session_id → raw_sessions(session_id)` is a FK.

**Status:** Storage foundation + WRITE/READ pipeline are in place: `POST /users/{id}/sessions/{sid}/extract` (extract facts → embed → store) and `GET /users/{id}/facts/search` (`ranking=weighted` Generative-Agents-style relevance·recency·importance, or `ranking=relevance` cosine). Still to come: forgetting/update (`valid_until`, Mem0 ADD/UPDATE/NOOP/CONFLICT), reflections, the T1/T2/T3 eval harness, and re-wiring the live voice client. The old MongoDB date-text model (`interactions`/`diaries`/`tasks`/`emotion_analyses`, `/ingest-text`, `/organize-now`, `/context`) has been removed.

### Profile System (`settings/`)

Hardware profiles are JSON files loaded by `config.py`:
- `settings/assistant_profile.json` — defaults
- `settings/assistant_profile.pc.json` — PC overrides
- `settings/assistant_profile.pi.json` — Raspberry Pi overrides

Profiles specify audio device names, wakeword engine, wake phrases, sample rate, assistant persona/instructions, and language (`ko`).

Custom wakeword ONNX models live in `models/wakewords/`.
