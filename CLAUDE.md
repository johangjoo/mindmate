# Repository guide

Read README.md and HANDOFF.md for the current architecture and status.
API routes live in server/main.py; client endpoints are in src/memory_server_client.py and src/tts_client.py.
The active wakeword engines are sherpa and porcupine.
The memory client already uses the PostgreSQL-backed memory-pack/sessions/extract/recall-detail routes.
CosyVoice runtime source stays at tts_experiments/cosyvoice3 for compatibility with launch scripts.
Training/comparison tools and historical notes are maintained in the separate mindmate-lab repository.

Run offline regression checks with `.venv/Scripts/python.exe -m unittest discover -s tests -v`.
Hardware checks and eval/ scripts may require devices, a database or paid APIs; inspect them before execution.
Do not commit .env, recordings, private speaker profiles, model weights, datasets or generated outputs.
