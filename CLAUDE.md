# Repository guide

Read README.md and HANDOFF.md for the current architecture and status.
User writing preference (2026-11-18): do not add marketing slogans, sentimental copy, decorative subtitles or redundant feature descriptions to apps, websites, documents or PPTs. Remove existing fluff instead of merely changing its tone. Use concise feature names, actual states, values and necessary action guidance. Preserve user/DB/transcript/model observation text. Keep necessary data-transfer/storage and error-recovery information brief and relevant. See AGENTS.md for the shared rule.
This repo is shared with Codex. Before working, read collab/README.md and claim the task in collab/TASKS.md; never edit files listed under another agent's in-progress task; append results to collab/LOG.md.
For memory work, start with [the canonical memory handoff](docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md). It distinguishes implemented behavior, known limitations and next steps. Update that document when changing memory behavior.
API routes live in server/main.py; client endpoints are in src/memory_server_client.py and src/tts_client.py.
The active wakeword engines are sherpa and porcupine.
The memory client already uses the PostgreSQL-backed memory-pack/sessions/extract/recall-detail routes.
CosyVoice runtime source stays at tts_experiments/cosyvoice3 for compatibility with launch scripts.
Training/comparison tools are maintained in the separate mindmate-lab repository. Research documents are categorized under docs/기억, docs/목소리 and docs/전체발표; archived work notes and generators remain locally in mindmate-lab/docs/history.

Run offline regression checks with `.venv/Scripts/python.exe -m unittest discover -s tests -v`.
Hardware checks and eval/ scripts may require devices, a database or paid APIs; inspect them before execution.
Do not commit .env, recordings, private speaker profiles, model weights, datasets or generated outputs.
