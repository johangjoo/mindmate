import os
import unittest

from server.future_tasks import list_future_tasks


@unittest.skipUnless(os.getenv('MINDMATE_TEST_DATABASE_URL'),'explicit PostgreSQL TEMP test')
class TaskPageTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn=psycopg.connect(os.environ['MINDMATE_TEST_DATABASE_URL'],row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute('''CREATE TEMP TABLE future_tasks(task_id SERIAL PRIMARY KEY,user_id TEXT,
            title TEXT,status TEXT DEFAULT 'pending',due_date DATE,due_time TIME,scheduled_at TIMESTAMPTZ,
            timezone TEXT DEFAULT 'Asia/Seoul')''')
        self.assertEqual(self.conn.execute("SELECT relpersistence FROM pg_class WHERE oid='future_tasks'::regclass").fetchone()['relpersistence'],'t')

    def test_many_old_rows_do_not_hide_upcoming_and_overdue_pages_continue(self):
        self.conn.execute('''INSERT INTO future_tasks(user_id,title,due_date,scheduled_at)
            SELECT 'u','old',CURRENT_DATE-2,NOW()-INTERVAL '2 days' FROM generate_series(1,501)''')
        self.conn.execute("INSERT INTO future_tasks(user_id,title,due_date,scheduled_at) VALUES('u','next',CURRENT_DATE+1,NOW()+INTERVAL '1 day')")
        self.assertEqual([r['title'] for r in list_future_tasks(self.conn,'u',bucket='pending_upcoming')],['next'])
        a=list_future_tasks(self.conn,'u',bucket='pending_overdue',limit=500)
        b=list_future_tasks(self.conn,'u',bucket='pending_overdue',limit=500,offset=500)
        self.assertEqual((len(a),len(b)),(500,1))
        self.assertFalse({r['task_id'] for r in a}&{r['task_id'] for r in b})

    def test_exact_deadline_date_only_and_tenant(self):
        self.conn.execute('''INSERT INTO future_tasks(user_id,title,due_date,scheduled_at) VALUES
            ('u','deadline',CURRENT_DATE,NOW()),
            ('u','today',(NOW() AT TIME ZONE 'Asia/Seoul')::date,NULL),
            ('u','yesterday',(NOW() AT TIME ZONE 'Asia/Seoul')::date-1,NULL),
            ('other','foreign',CURRENT_DATE+1,NOW()+INTERVAL '1 day')''')
        self.assertEqual({r['title'] for r in list_future_tasks(self.conn,'u',bucket='pending_overdue')},{'deadline','yesterday'})
        self.assertEqual({r['title'] for r in list_future_tasks(self.conn,'u',bucket='pending_upcoming')},{'today'})

    def test_invalid_bucket_never_enters_sql(self):
        with self.assertRaises(ValueError):list_future_tasks(self.conn,'u',bucket='bad')
