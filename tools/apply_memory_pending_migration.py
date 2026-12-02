"""Apply only the P5 queue migration; never rebuild/extract existing memories.

Run from the checkout: .venv/Scripts/python.exe -m tools.apply_memory_pending_migration
"""
from pathlib import Path

import psycopg

from server.database import DATABASE_URL


def main():
    migration = Path(__file__).resolve().parents[1] / 'server/migrations/006_memory_pending.sql'
    with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute(migration.read_text(encoding='utf-8'))
        count = conn.execute('SELECT count(*) FROM memory_pending_sessions').fetchone()[0]
    print(f'P5 queue schema ready; receipt rows: {count}. No historical sessions enqueued.')


if __name__ == '__main__':
    main()
