"""Run with python -m tools.apply_response_language_migration. Default is a dry run."""
import argparse
import json
from pathlib import Path

import psycopg

from server.database import DATABASE_URL


MIGRATION = Path(__file__).resolve().parents[1] / 'server/migrations/011_response_language.sql'
FIELDS = ('response_language', 'response_language_version')


def _columns(conn, table):
    return conn.execute('''
        SELECT a.attname, a.atttypid, a.attnotnull, pg_get_expr(d.adbin, d.adrelid),
               c.conname, c.convalidated, pg_get_constraintdef(c.oid)
        FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        LEFT JOIN pg_constraint c ON c.conrelid=a.attrelid AND c.contype='c' AND a.attnum=ANY(c.conkey)
        WHERE a.attrelid=%s::regclass AND a.attname=ANY(%s) AND NOT a.attisdropped
        ORDER BY a.attname, c.conname
    ''', (table, list(FIELDS))).fetchall()


def _fingerprints(conn, *, full=False):
    # No keys, names or other profile values leave PostgreSQL.
    return conn.execute('''
        SELECT sha256(convert_to((to_jsonb(u) - %s::text[])::text, 'UTF8'))
        FROM public.users u ORDER BY user_id
    ''', ([] if full else list(FIELDS),)).fetchall()


def migrate(dsn, action='dry-run'):
    if action not in ('dry-run', 'apply', 'rollback-unused'):
        raise ValueError('Unknown action')
    ddl = MIGRATION.read_text(encoding='utf-8')
    with psycopg.connect(dsn, connect_timeout=8) as conn:
        conn.execute("SET LOCAL lock_timeout='4s'")
        conn.execute("SET LOCAL statement_timeout='30s'")
        conn.execute('SET LOCAL search_path=pg_catalog,public')
        conn.execute('CREATE TEMP TABLE expected_language_schema (user_id text) ON COMMIT DROP')
        conn.execute(ddl.replace('ALTER TABLE users', 'ALTER TABLE pg_temp.expected_language_schema'))
        expected = _columns(conn, 'pg_temp.expected_language_schema')
        conn.execute('LOCK TABLE public.users IN ACCESS EXCLUSIVE MODE')
        original = _columns(conn, 'public.users')
        if len(expected) != 2 or (original and original != expected):
            raise RuntimeError('Unexpected language columns or constraints. No changes committed.')
        before = _fingerprints(conn)
        prior = _fingerprints(conn, full=True)
        if action == 'rollback-unused':
            if not original or conn.execute("""
                SELECT EXISTS (SELECT 1 FROM public.users
                    WHERE response_language <> 'ko' OR response_language_version <> 0)
            """).fetchone()[0]:
                raise RuntimeError('Rollback requires both columns and no saved edits.')
            conn.execute('ALTER TABLE public.users DROP COLUMN response_language, '
                         'DROP COLUMN response_language_version')
        else:
            sql = ddl.replace('ALTER TABLE users', 'ALTER TABLE public.users')
            conn.execute(sql)
            if _columns(conn, 'public.users') != expected:
                raise RuntimeError('Column verification failed')
            first = _fingerprints(conn, full=True)
            if original and prior != first:
                raise RuntimeError('Stored language settings changed')
            if not original and conn.execute("""
                SELECT EXISTS (SELECT 1 FROM public.users
                    WHERE response_language <> 'ko' OR response_language_version <> 0)
            """).fetchone()[0]:
                raise RuntimeError('Incorrect defaults')
            conn.execute(sql)
            if first != _fingerprints(conn, full=True) or _columns(conn, 'public.users') != expected:
                raise RuntimeError('Replay failed')
        if before != _fingerprints(conn):
            raise RuntimeError('Existing user data changed')
        if action == 'dry-run':
            conn.rollback()
    return dict(action=action, users=len(before), existing_data_unchanged=True,
                columns_preexisting=bool(original), replay_checked=action != 'rollback-unused')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--apply', action='store_true')
    actions.add_argument('--rollback-unused', action='store_true')
    args = parser.parse_args()
    mode = 'apply' if args.apply else 'rollback-unused' if args.rollback_unused else 'dry-run'
    print(json.dumps(migrate(DATABASE_URL, mode)))
