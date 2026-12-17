"""Apply only additive schedule receipt migration 009; never run model calls."""
from pathlib import Path

import psycopg

from server.database import DATABASE_URL


def main():
    path = Path(__file__).resolve().parents[1] / 'server/migrations/009_immediate_tasks.sql'
    with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
        conn.execute("SET LOCAL lock_timeout='5s'")
        conn.execute('SET LOCAL search_path=public')
        conn.execute(path.read_text(encoding='utf-8'))
    print('Immediate schedule receipt tables ready. No facts, tasks or raw dialogue changed.')


if __name__ == '__main__':
    main()
