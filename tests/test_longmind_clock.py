from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import os
import re
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from pgvector.psycopg import register_vector

from eval.longmind_clock import (
    at_session_date, clock_sql, python_clock, ClockConnection,
    prepare_clock_defaults, fresh_shared_pack,
)
from server import memory, memory_policy
from server.future_tasks import normalize_task

ROOT = Path(__file__).resolve().parents[1]


class ClockTests(unittest.TestCase):
    def test_python_dates_and_instance_checks(self):
        original_date = memory_policy.date
        with python_clock(at_session_date(date(2026, 9, 12))):
            self.assertEqual(memory.server_today(), date(2026, 9, 12))
            self.assertEqual(memory_policy.date.today(), date(2026, 9, 12))
            self.assertEqual(memory.datetime.now(timezone.utc).hour, 11)
            self.assertEqual(memory_policy.recency_score({'event_time': date(2026, 9, 12)}), 1)
            self.assertIsInstance(datetime(2026, 9, 12), memory.datetime)
            self.assertIsInstance(date(2026, 9, 12), memory_policy.date)
        self.assertIs(memory_policy.date, original_date)

    def test_sql_clock_preserves_literals_comments_and_parameters(self):
        query = "SELECT CURRENT_DATE, NOW(), CURRENT_TIMESTAMP, %s, 'NOW()', \"CURRENT_DATE\" -- NOW()\n/* CURRENT_DATE */ $$NOW()$$"
        rendered = clock_sql(query, at_session_date(date(2026, 10, 15)))
        self.assertIn("DATE '2026-10-15'", rendered)
        self.assertEqual(rendered.count("TIMESTAMPTZ '2026-10-15T20:00:00+09:00'"), 2)
        self.assertIn("%s, 'NOW()', \"CURRENT_DATE\" -- NOW()", rendered)
        self.assertIn("/* CURRENT_DATE */ $$NOW()$$", rendered)

    def test_future_normalization_uses_observed_day(self):
        quote = '캡스톤 발표가 10월 29일로 미뤄졌어'
        task = dict(title='캡스톤 발표', due_date='2026-10-29', due_time=None,
                    time_precision='date', source_turn_index=0, source_quote=quote)
        with python_clock(at_session_date(date(2026, 10, 15))):
            self.assertEqual(normalize_task(task, [{'role':'user', 'text':quote}])['due_date'], date(2026, 10, 29))
        with python_clock(at_session_date(date(2026, 10, 30))):
            with self.assertRaises(ValueError):
                normalize_task(task, [{'role':'user', 'text':quote}])

    def test_reject_production_schema_and_naive_time(self):
        with self.assertRaises(ValueError):
            ClockConnection(None, 'public', at_session_date(date(2026, 9, 3)))
        with self.assertRaises(ValueError):
            clock_sql('SELECT NOW()', datetime(2026, 9, 3))


@unittest.skipUnless(os.getenv('LONGMIND_TEST_DATABASE_URL'), 'requires isolated-schema PostgreSQL test URL')
class DatabaseClockTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['LONGMIND_TEST_DATABASE_URL'], connect_timeout=6, row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        register_vector(self.conn)
        self.schema = 'lmme_run_test_' + uuid4().hex
        self.conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.conn.execute(sql.SQL('SET LOCAL search_path TO {}, pg_catalog').format(sql.Identifier(self.schema)))
        text = (ROOT/'server/schema.sql').read_text(encoding='utf-8')
        for table in ('users', 'raw_sessions', 'memory_facts', 'user_memory_sections'):
            ddl = re.search(r'CREATE TABLE IF NOT EXISTS '+table+r' \([\s\S]*?\n\);', text).group(0)
            # The table/serial sequences are created in this transaction's new schema.
            self.conn.execute(ddl.replace('VECTOR(1536)', 'public.vector(1536)'))
        prepare_clock_defaults(self.conn, self.schema)
        self.conn.execute("INSERT INTO raw_sessions(session_id,user_id) VALUES ('s1','test'),('s9','test')")
        self.vector = np.zeros(1536, dtype=np.float32); self.vector[0] = 1

    def wrapped(self, day):
        return ClockConnection(self.conn, self.schema, at_session_date(date.fromisoformat(day)))

    def test_future_date_update_expires_old_date_at_virtual_now(self):
        first = {'content':'캡스톤 발표일은 10월 22일이다', 'memory_type':'task',
                 'event_time':'2026-10-22', 'importance':5, 'scope':'shared'}
        with python_clock(at_session_date(date(2026,9,3))), patch.object(memory,'embed',return_value=self.vector):
            rows = memory.store_facts(self.wrapped('2026-09-03'),'test','s1',date(2026,9,3),[first])
            old_id = rows[0]['fact']['memory_id']
            self.assertEqual(rows[0]['fact']['created_at'].date(), date(2026,9,3))
            self.assertEqual(rows[0]['fact']['selection_status'], 'candidate')
            self.assertIn('22일', fresh_shared_pack(self.wrapped('2026-09-03'),'test')['section_text'])
        revised = first | {'content':'캡스톤 발표일은 10월 29일로 변경되었다','event_time':'2026-10-29'}
        # Mock the semantic LLM decision, not the actual SQL storage/selection path.
        with python_clock(at_session_date(date(2026,10,15))), patch.object(memory,'embed',return_value=self.vector), \
             patch.object(memory,'decide_update',return_value={'action':'UPDATE','target_id':old_id,'reason':'fixture'}) as decide:
            memory.store_facts(self.wrapped('2026-10-15'),'test','s9',date(2026,10,15),[revised])
            decide.assert_called_once()
            old = self.conn.execute('SELECT * FROM memory_facts WHERE memory_id=%s',(old_id,)).fetchone()
            self.assertEqual(old['valid_until'], date(2026,10,15))
            self.assertEqual(old['last_reviewed_at'].date(), date(2026,10,15))
            text = fresh_shared_pack(self.wrapped('2026-10-15'),'test')['section_text']
            self.assertIn('29일', text); self.assertNotIn('22일', text)
        with python_clock(at_session_date(date(2026,10,18))):
            self.assertIn('29일', fresh_shared_pack(self.wrapped('2026-10-18'),'test')['section_text'])

    def test_expiry_boundary_and_cache_refresh(self):
        row = {'content':'7일 경계 검사', 'memory_type':'knowledge','event_time':'2026-09-07',
               'valid_until':'2026-09-14','scope':'shared','importance':5}
        with python_clock(at_session_date(date(2026,9,8))), patch.object(memory,'embed',return_value=self.vector):
            memory.store_facts(self.wrapped('2026-09-08'),'test','s1',date(2026,9,8),[row])
        for day, included in [('2026-09-13',True),('2026-09-14',False)]:
            with python_clock(at_session_date(date.fromisoformat(day))):
                self.assertEqual('경계 검사' in fresh_shared_pack(self.wrapped(day),'test')['section_text'], included)

    def test_no_public_fallback_and_sql_default(self):
        wrapped = self.wrapped('2026-09-12')
        row = wrapped.execute("INSERT INTO users(user_id,user_name,api_key) VALUES ('test','test','fake') RETURNING created_at").fetchone()
        self.assertEqual(row['created_at'], at_session_date(date(2026,9,12)))
        self.assertEqual(self.conn.execute('SELECT current_schema() AS s').fetchone()['s'], self.schema)
        with self.assertRaises(psycopg.errors.UndefinedTable):
            wrapped.execute('SELECT * FROM reflections')  # deliberately absent in isolated schema


if __name__ == '__main__':
    unittest.main()
