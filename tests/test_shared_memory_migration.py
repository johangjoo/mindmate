"""Common-memory migration checks in PostgreSQL TEMP tables only."""
import os
from pathlib import Path
import unittest


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table PostgreSQL check')
class SharedMigrationTests(unittest.TestCase):
    def test_preserves_content_and_policy_and_is_idempotent(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row) as conn:
            conn.execute('''CREATE TEMP TABLE memory_facts(memory_id INT PRIMARY KEY, user_id TEXT,
                scope TEXT,owner_character_id TEXT,content TEXT, event_time DATE, valid_until DATE,
                selection_status TEXT,sensitivity TEXT,embedding TEXT,domain_tags TEXT[],source_session_id TEXT)''')
            conn.execute('''CREATE TEMP TABLE user_memory_sections(user_id TEXT,section_key TEXT,section_text TEXT)''')
            conn.execute('''CREATE TEMP TABLE memory_pending_sessions(enqueue_id BIGINT,user_id TEXT,
                character_id TEXT NOT NULL,completed_at TIMESTAMPTZ)''')
            conn.execute('''INSERT INTO memory_facts VALUES
                (1,'u','character_private','study','unchanged','2026-09-03',NULL,'selected','normal','[1,2]',ARRAY['study'],'s1'),
                (2,'u','character_private','cooking','archived','2026-09-07','2026-09-14','archived','normal','[3,4]',ARRAY['cooking'],'s2'),
                (3,'u','blocked','cooking','protected','2026-09-12',NULL,'blocked','sensitive','[5,6]',ARRAY['health'],'s3'),
                (4,'v','shared',NULL,'other user','2026-09-03',NULL,'candidate','normal','[7,8]',ARRAY['study'],'s4')''')
            conn.execute("INSERT INTO user_memory_sections VALUES ('u','shared','old'),('u','study','old private'),('v','shared','keep')")
            before=conn.execute('SELECT * FROM memory_facts ORDER BY memory_id').fetchall()
            migration=(Path(__file__).resolve().parents[1]/'server/migrations/007_user_shared_memory.sql').read_text(encoding='utf-8')
            migration=migration.replace('public.', 'pg_temp.')
            conn.execute(migration)
            after=conn.execute('SELECT * FROM memory_facts ORDER BY memory_id').fetchall()
            expected=[dict(r,scope='shared',owner_character_id=None) if r['scope']=='character_private' else r for r in before]
            self.assertEqual(after, expected)
            self.assertEqual(conn.execute('SELECT * FROM user_memory_sections').fetchall(),
                             [dict(user_id='v',section_key='shared',section_text='keep')])
            conn.execute("INSERT INTO memory_pending_sessions VALUES (1,'u',NULL,NULL)")
            conn.execute(migration)
            self.assertEqual(conn.execute('SELECT * FROM memory_facts ORDER BY memory_id').fetchall(),expected)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM user_memory_sections').fetchone()['n'],1)
            conn.rollback()


if __name__ == '__main__':
    unittest.main()
