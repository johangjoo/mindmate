# Project Structure

MindMate는 Realtime voice client와 PostgreSQL 기반 memory server가 분리된 구조입니다.

## Top-level Folders

| Path | Role |
|---|---|
| `src/` | wakeword, microphone/speaker I/O, OpenAI Realtime client |
| `server/` | FastAPI long-term memory server |
| `eval/` | 장기기억 정확도, token, cost, latency 평가 |
| `docs/` | 설계 문서, 발표 자료, 분석 자료 |
| `settings/` | PC/Pi 실행 profile JSON |
| `tools/` | seed, model download, wakeword test utilities |
| `models/` | local ASR/wakeword model assets |
| `outputs/` | generated reports and outputs |

## Runtime Split

```text
src/main.py
  -> load .env/settings
  -> wait for wakeword
  -> create OpenAI Realtime session
  -> send/receive audio
  -> save session to memory server

server/main.py
  -> create/read users
  -> store raw sessions
  -> extract memory facts
  -> retrieve memory facts/reflections
  -> build Realtime memory block
```

## Server Data Tables

| Table | Purpose |
|---|---|
| `users` | user profile and API key |
| `raw_sessions` | original conversation session, transcript, active `character_id` |
| `characters` | study/cooking character definitions |
| `memory_facts` | extracted long-term memory with pgvector embedding |
| `reflections` | higher-level insights |
| `policy_decisions` | MAP and character routing decision logs |
| `eval_results` | experiment results for reports |

## Character-aware Memory Direction

The project now frames memory as a routing problem, not just a storage problem.

- `shared` memories are available to every character.
- `character_private` memories are attached to one owner such as `study` or `cooking`.
- `blocked` memories can be excluded from prompt injection.
- Character prompts live in `characters.system_prompt`; switch behavior lives in `characters.switch_rules`.
- `valid_until` excludes outdated facts.
- `confidence`, `sensitivity`, and `conflict_group_id` support defensible evaluation and update handling.

## Important Files

| Path | Description |
|---|---|
| `codex3.md` | research direction, evaluation plan, implementation priorities |
| `next.md` | execution checklist |
| `server/schema.sql` | current database schema |
| `server/memory.py` | extraction/retrieval/memory block logic |
| `server/character_memory.py` | character-aware memory pack builder |
| `server/memory_policy.py` | deterministic MAP allow/block policy |
| `server/fixtures/character_memory_seed.json` | study/cooking seed dataset |
| `tools/seed_character_memory.py` | seed loader |
| `eval/build_result1_docx.py` | presentation document generator |
