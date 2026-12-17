"""Apply only migration 007. Content and source records are preserved.

Run with the old API stopped; restart the updated API after this transaction.
The ordinary shared cache is rebuilt lazily by the new code (no paid API).
"""
from pathlib import Path

import psycopg

from server.database import DATABASE_URL


def main():
    migration = Path(__file__).resolve().parents[1] / 'server/migrations/007_user_shared_memory.sql'
    with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute(migration.read_text(encoding='utf-8'))
        private_count = conn.execute("SELECT count(*) FROM public.memory_facts WHERE scope='character_private'").fetchone()[0]
        cache_count = conn.execute("SELECT count(*) FROM public.user_memory_sections WHERE section_key<>'shared'").fetchone()[0]
        assert private_count == cache_count == 0
    print('Common memory migration complete. No transcripts or fact content were deleted.')


if __name__ == '__main__':
    main()
