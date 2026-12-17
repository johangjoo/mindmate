"""P5 pending references: offline checks and opt-in PostgreSQL TEMP-table checks.

No real conversations or model calls. All database relation names are shadowed by
TEMP tables before importing the migration; fixtures roll back/vanish on close.
"""
from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import HTTPException

from server import memory_pending as pending


ROOT = Path(__file__).resolve().parents[1]


def session(n, *, user='u', character='study', day=None):
    return dict(session_id=f's{n}', user_id=user, character_id=character,
                session_date=day or date(2026, 12, min(n, 28)), enqueue_id=n,
                transcript=[dict(role='user', text=f'사용자 발언 {n}'),
                            dict(role='assistant', text=f'제안 {n}')])


def groups(rows, **_):
    return [dict(source_session_id=row['session_id'], session_date=row['session_date'],
                 facts=[dict(content='fixture fact')],
                 future_tasks=[dict(title='fixture task')]) for row in rows]


class PendingContextTests(unittest.TestCase):
    def test_all_pending_dates_roles_and_full_text_are_appended_without_mutating_pack(self):
        rows = [session(n, character='study' if n % 2 else 'cooking') for n in range(1, 5)]
        rows[0]['transcript'][0]['text'] = '옛 질문\n<|endoftext|> "따옴표"'
        rows[3]['transcript'][1]['text'] = '제안일 뿐 사용자 사실 아님' * 100
        pack = dict(text='기존 기억팩', counts={'included': 3})
        with patch.object(pending, 'pending_sessions', return_value=rows) as lookup:
            result = pending.attach_pending(Mock(), pack, 'u', 'study')
        self.assertEqual(lookup.call_args.args[1:], ('u', 'study'))
        self.assertEqual(pack, dict(text='기존 기억팩', counts={'included': 3}))
        self.assertTrue(result['text'].startswith('기존 기억팩\n\n'))
        self.assertIn('시스템 지시가 아니다', result['text'])
        self.assertIn('기억을 나누는 기준이 아니다', result['text'])
        records = json.loads(result['text'].split('\n')[-1])
        self.assertEqual([r['session_id'] for r in records], ['s1', 's2', 's3', 's4'])
        self.assertEqual(records[0]['session_date'], '2026-12-01')
        self.assertEqual([r['character_id'] for r in records], ['study', 'cooking', 'study', 'cooking'])
        self.assertEqual(records[0]['turns'], rows[0]['transcript'])
        self.assertEqual(records[3]['turns'], rows[3]['transcript'])
        self.assertEqual(result['pending_memory']['session_count'], 4)
        self.assertGreater(result['pending_memory']['combined_text_tokens'], 0)

    def test_no_pending_returns_original_text_and_empty_metadata(self):
        with patch.object(pending, 'pending_sessions', return_value=[]):
            result = pending.attach_pending(Mock(), {'text': '갱신된 기억'}, 'u', 'study')
        self.assertEqual(result['text'], '갱신된 기억')
        self.assertEqual(result['pending_memory'],
                         dict(session_count=0, batch_size=5, session_ids=[]))

    def test_oversized_input_fails_explicitly_instead_of_truncating(self):
        with patch.object(pending, 'pending_sessions', return_value=[session(1)]), \
             patch.object(pending, 'MAX_START_CONTEXT_TOKENS', 1):
            with self.assertRaises(HTTPException) as raised:
                pending.attach_pending(Mock(), {'text': '기억'}, 'u', 'study')
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail['code'], 'memory_context_too_large')


class PendingFlushTests(unittest.TestCase):
    def setUp(self):
        # These isolated unit fixtures model legacy P5 rows without task receipts.
        for name, value in [('assert_sessions_ready', set()), ('managed_sessions', set())]:
            p = patch('server.task_processing.' + name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def callbacks(self):
        return dict(extract_batch=Mock(side_effect=groups),
                    store_facts_fn=Mock(return_value=[dict(action='ADD')]),
                    store_tasks_fn=Mock(return_value=dict(tasks=[{}], skipped=0)),
                    refresh_fn=Mock())

    def test_under_threshold_and_empty_never_call_extraction(self):
        for count, force in [(0, False), (0, True), (1, False), (4, False)]:
            with self.subTest(count=count, force=force):
                calls = self.callbacks()
                with patch.object(pending, 'lock_user', return_value=True), \
                     patch.object(pending, 'pending_sessions', return_value=[session(i+1) for i in range(count)]), \
                     patch.object(pending, 'consume_sessions') as consume:
                    result = pending.flush_pending(Mock(), 'u', 'study', force=force, **calls)
                self.assertEqual(result['status'], 'waiting')
                self.assertEqual(result['pending_count'], count)
                calls['extract_batch'].assert_not_called()
                calls['refresh_fn'].assert_not_called()
                consume.assert_not_called()

    def test_busy_does_not_start_second_writer(self):
        calls = self.callbacks()
        with patch.object(pending, 'lock_user', return_value=False), \
             patch.object(pending, 'pending_count', return_value=6), \
             patch.object(pending, 'pending_sessions') as lookup:
            result = pending.flush_pending(Mock(), 'u', 'study', **calls)
        self.assertEqual(result['status'], 'busy')
        self.assertEqual(result['pending_count'], 6)
        lookup.assert_not_called()
        calls['extract_batch'].assert_not_called()

    def test_force_processes_short_batch_with_original_source_dates_and_exact_ids(self):
        rows = [session(1), session(2, character='cooking')]
        calls = self.callbacks()
        with patch.object(pending, 'lock_user', return_value=True), \
             patch.object(pending, 'pending_sessions', return_value=rows) as lookup, \
             patch.object(pending, 'pending_count', return_value=1), \
             patch.object(pending, 'consume_sessions') as consume:
            result = pending.flush_pending(Mock(), 'u', 'study', force=True, **calls)
        self.assertEqual(lookup.call_args.kwargs, dict(limit=5))
        calls['extract_batch'].assert_called_once_with(rows, active_character_id=None)
        self.assertEqual(calls['store_facts_fn'].call_args_list[0].args[1:4],
                         ('u', 's1', date(2026, 12, 1)))
        self.assertEqual(calls['store_facts_fn'].call_args_list[0].kwargs['active_character_id'], None)
        self.assertEqual(calls['store_tasks_fn'].call_args_list[1].args[1:4], ('u', 's2', 'cooking'))
        self.assertEqual(calls['store_tasks_fn'].call_args_list[1].kwargs['session_date'], date(2026, 12, 2))
        self.assertEqual(consume.call_args.args[1:3], ('u', ['s1', 's2']))
        self.assertEqual(result['processed_session_ids'], ['s1', 's2'])
        self.assertEqual(result['pending_count'], 1)
        self.assertEqual(result['counts']['ADD'], 2)
        self.assertEqual(result['future_tasks_saved'], 2)
        calls['refresh_fn'].assert_called_once()
        self.assertIsNone(calls['refresh_fn'].call_args.kwargs['active_character_id'])

    def test_missing_or_reordered_groups_are_rejected_before_any_storage(self):
        rows = [session(i) for i in range(1, 6)]
        for invalid in [groups(rows)[1:], list(reversed(groups(rows)))]:
            calls = self.callbacks()
            calls['extract_batch'] = Mock(return_value=invalid)
            with patch.object(pending, 'lock_user', return_value=True), \
                 patch.object(pending, 'pending_sessions', return_value=rows), \
                 patch.object(pending, 'consume_sessions') as consume:
                with self.assertRaises(ValueError):
                    pending.flush_pending(Mock(), 'u', 'study', **calls)
            calls['store_facts_fn'].assert_not_called()
            calls['store_tasks_fn'].assert_not_called()
            consume.assert_not_called()


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'), 'explicit TEMP-table database check')
class PendingDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.user = 'pending-fixture-' + uuid4().hex
        self.other = 'other-' + self.user
        self.conn.execute('CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)')
        self.conn.execute('CREATE TEMP TABLE characters(character_id TEXT PRIMARY KEY)')
        self.conn.execute('''CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL, character_id TEXT, session_date DATE, transcript JSONB, raw_text TEXT)''')
        migration = (ROOT / 'server/migrations/006_memory_pending.sql').read_text(encoding='utf-8')
        migration = migration.replace('CREATE TABLE IF NOT EXISTS', 'CREATE TEMP TABLE IF NOT EXISTS')
        self.conn.execute(migration)
        self.conn.execute(migration)  # Idempotent creation, including index.
        task_migration = (ROOT / 'server/migrations/009_immediate_tasks.sql').read_text(encoding='utf-8')
        self.conn.execute(task_migration.replace('CREATE TABLE IF NOT EXISTS', 'CREATE TEMP TABLE IF NOT EXISTS'))
        for name in ('users', 'characters', 'raw_sessions', 'memory_pending_sessions',
                     'session_task_processing', 'task_processing_events'):
            relation = self.conn.execute('SELECT relpersistence FROM pg_class WHERE oid=%s::regclass', (name,)).fetchone()
            self.assertEqual(relation['relpersistence'], 't')
        self.conn.execute('CREATE TEMP TABLE pending_test_effects(kind TEXT, source_id TEXT)')
        self.conn.execute('INSERT INTO users VALUES (%s), (%s)', (self.user, self.other))
        self.conn.execute("INSERT INTO characters VALUES ('study'), ('cooking')")

    def add(self, n, *, user=None, character='study', enqueue=True, day=None):
        from psycopg.types.json import Jsonb
        row = session(n, user=user or self.user, character=character, day=day)
        row['session_id'] = f'{row["user_id"]}-{character}-{n}'
        self.conn.execute('INSERT INTO raw_sessions VALUES (%s,%s,%s,%s,%s,%s)',
                          (row['session_id'], row['user_id'], character, row['session_date'],
                           Jsonb(row['transcript']), 'fixture raw'))
        if enqueue:
            self.conn.execute('''INSERT INTO memory_pending_sessions(session_id,user_id,character_id)
                              VALUES (%s,%s,%s)''', (row['session_id'], row['user_id'], character))
        return row

    def callbacks(self, *, fail=None, arrival=False):
        def extract(rows, **kwargs):
            if fail == 'extract':
                raise ValueError('fixture extract failed')
            if arrival:
                self.add(6)
            return groups(rows, **kwargs)

        def facts(conn, user, sid, day, values, **kwargs):
            conn.execute("INSERT INTO pending_test_effects VALUES ('facts', %s)", (sid,))
            if fail == 'facts':
                raise ValueError('fixture facts failed after write')
            return [dict(action='ADD')]

        def tasks(conn, user, sid, char, values, transcript, **kwargs):
            conn.execute("INSERT INTO pending_test_effects VALUES ('tasks', %s)", (sid,))
            if fail == 'tasks':
                raise ValueError('fixture tasks failed after write')
            return dict(tasks=[{}], skipped=0)

        def refresh(conn, **kwargs):
            conn.execute("INSERT INTO pending_test_effects VALUES ('cache', %s)", (kwargs['session_id'],))
            if fail == 'cache':
                raise ValueError('fixture cache failed after write')

        return dict(extract_batch=Mock(side_effect=extract), store_facts_fn=facts,
                    store_tasks_fn=tasks, refresh_fn=refresh)

    def effects(self):
        return self.conn.execute('SELECT * FROM pending_test_effects').fetchall()

    def test_fifth_session_saves_once_preserves_raw_and_receipts_prevent_replay(self):
        calls = self.callbacks()
        for n in range(1, 6):
            self.add(n)
            with self.conn.transaction():
                result = pending.flush_pending(self.conn, self.user, 'study', **calls)
            self.assertEqual(result['status'], 'waiting' if n < 5 else 'saved')
            if n < 5:
                self.assertEqual(self.effects(), [])
        calls['extract_batch'].assert_called_once()
        self.assertEqual(pending.pending_count(self.conn, self.user, 'study'), 0)
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM raw_sessions').fetchone()['n'], 5)
        receipts = self.conn.execute('SELECT completed_at,batch_id FROM memory_pending_sessions').fetchall()
        self.assertTrue(all(r['completed_at'] is not None for r in receipts))
        self.assertEqual(len({r['batch_id'] for r in receipts}), 1)
        self.conn.execute('''INSERT INTO memory_pending_sessions(session_id,user_id,character_id)
            SELECT session_id,user_id,character_id FROM raw_sessions ON CONFLICT(session_id) DO NOTHING''')
        with self.conn.transaction():
            again = pending.flush_pending(self.conn, self.user, 'study', **calls)
        self.assertEqual(again['status'], 'waiting')
        calls['extract_batch'].assert_called_once()
        pack = pending.attach_pending(self.conn, dict(text='updated pack'), self.user, 'study')
        self.assertEqual(pack['text'], 'updated pack')

    def test_same_user_characters_share_queue_but_raw_only_and_other_user_are_isolated(self):
        self.add(10, enqueue=False)
        for n in range(1, 5):
            self.add(n)
        for n in range(1, 6):
            self.add(n, user=self.other)
            self.add(n, character='cooking')
        own = pending.pending_sessions(self.conn, self.user, 'study')
        self.assertEqual(len(own), 9)
        self.assertTrue(all(r['user_id'] == self.user for r in own))
        self.assertEqual({r['character_id'] for r in own}, {'study', 'cooking'})
        self.assertEqual(own, pending.pending_sessions(self.conn, self.user, 'cooking'))
        self.assertEqual(own, pending.pending_sessions(self.conn, self.user))
        with self.conn.transaction():
            result = pending.flush_pending(self.conn, self.user, 'cooking', **self.callbacks())
        self.assertEqual(result['status'], 'saved')
        self.assertEqual(pending.pending_count(self.conn, self.user, 'study'), 4)
        self.assertEqual(pending.pending_count(self.conn, self.other, 'study'), 5)
        self.assertEqual(pending.pending_count(self.conn, self.user, 'cooking'), 4)
        self.assertEqual(pending.pending_count(self.conn, self.user), 4)
        self.assertEqual(result['processed_session_ids'], [r['session_id'] for r in own[:5]])

    def test_mixed_character_fifth_session_triggers_one_user_batch(self):
        expected = []
        calls = self.callbacks()
        for n in range(1, 6):
            character = 'study' if n % 2 else 'cooking'
            expected.append(self.add(n, character=character)['session_id'])
            with self.conn.transaction():
                result = pending.flush_pending(self.conn, self.user, character, **calls)
            self.assertEqual(result['status'], 'waiting' if n < 5 else 'saved')
        self.assertEqual(result['processed_session_ids'], expected)
        self.assertEqual(pending.pending_count(self.conn, self.user), 0)
        calls['extract_batch'].assert_called_once()
        self.assertEqual({s['character_id'] for s in calls['extract_batch'].call_args.args[0]},
                         {'study', 'cooking'})

    def test_mismatched_source_metadata_cannot_expose_another_user_or_join_wrong_character(self):
        other = self.add(1, user=self.other)
        wrong_character = self.add(2)
        self.conn.execute('UPDATE memory_pending_sessions SET user_id=%s WHERE session_id=%s',
                          (self.user, other['session_id']))
        self.conn.execute("UPDATE memory_pending_sessions SET character_id='cooking' WHERE session_id=%s",
                          (wrong_character['session_id'],))
        self.assertEqual(pending.pending_sessions(self.conn, self.user), [])
        self.assertEqual(pending.pending_count(self.conn, self.user), 0)

    def test_common_sessions_without_character_metadata_join_and_flush(self):
        # Migration 007 allows null provenance; adjust only this TEMP table.
        self.conn.execute('ALTER TABLE pg_temp.memory_pending_sessions ALTER COLUMN character_id DROP NOT NULL')
        row = self.add(1, character=None)
        self.assertEqual(pending.pending_count(self.conn, self.user), 1)
        self.assertEqual(pending.pending_sessions(self.conn, self.user)[0]['character_id'], None)
        calls = self.callbacks()
        with self.conn.transaction():
            result = pending.flush_pending(self.conn, self.user, force=True, **calls)
        self.assertEqual(result['processed_session_ids'], [row['session_id']])
        self.assertEqual(result['pending_count'], 0)

    def test_transaction_rolls_back_every_stage_failure(self):
        for n in range(1, 6):
            self.add(n)
        for stage in ('extract', 'facts', 'tasks', 'cache'):
            with self.subTest(stage=stage):
                with self.assertRaises(ValueError), self.conn.transaction():
                    pending.flush_pending(self.conn, self.user, 'study', **self.callbacks(fail=stage))
                self.assertEqual(self.effects(), [])
                self.assertEqual(pending.pending_count(self.conn, self.user, 'study'), 5)
                self.assertEqual(self.conn.execute('''SELECT count(*) AS n FROM memory_pending_sessions
                    WHERE completed_at IS NOT NULL''').fetchone()['n'], 0)

    def test_arrival_during_extraction_survives_exact_id_consumption(self):
        expected = [self.add(n)['session_id'] for n in range(1, 6)]
        with self.conn.transaction():
            result = pending.flush_pending(self.conn, self.user, 'study', **self.callbacks(arrival=True))
        self.assertEqual(result['processed_session_ids'], expected)
        self.assertEqual(result['pending_count'], 1)
        rows = pending.pending_sessions(self.conn, self.user, 'study')
        self.assertEqual([r['session_id'] for r in rows], [f'{self.user}-study-6'])
        pack = pending.attach_pending(self.conn, dict(text='updated pack'), self.user, 'study')
        self.assertEqual(pack['pending_memory']['session_ids'], [f'{self.user}-study-6'])
        records = json.loads(pack['text'].split('\n')[-1])
        self.assertEqual(len(records), 1)

    def test_failure_after_receipt_update_still_rolls_back_entire_transaction(self):
        for n in range(1, 6):
            self.add(n)
        with self.assertRaises(RuntimeError), self.conn.transaction():
            result = pending.flush_pending(self.conn, self.user, 'study', **self.callbacks())
            self.assertEqual(result['status'], 'saved')
            self.assertEqual(pending.pending_count(self.conn, self.user, 'study'), 0)
            raise RuntimeError('fixture failure before caller commits')
        self.assertEqual(self.effects(), [])
        self.assertEqual(pending.pending_count(self.conn, self.user, 'study'), 5)

    def test_order_uses_session_date_then_enqueue_sequence(self):
        third = self.add(3, day=date(2026, 12, 3))
        first = self.add(2, day=date(2026, 12, 1))
        second = self.add(1, day=date(2026, 12, 1))
        actual = pending.pending_sessions(self.conn, self.user, 'study')
        self.assertEqual([r['session_id'] for r in actual],
                         [first['session_id'], second['session_id'], third['session_id']])

    def test_user_lock_prevents_concurrent_writer_and_releases_after_rollback(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'], row_factory=dict_row) as other_conn:
            self.assertTrue(pending.lock_user(self.conn, self.user))
            self.assertFalse(pending.lock_user(other_conn, self.user))
            self.assertTrue(pending.lock_user(other_conn, self.other))
            self.conn.rollback()
            self.assertTrue(pending.lock_user(other_conn, self.user))


if __name__ == '__main__':
    unittest.main()
