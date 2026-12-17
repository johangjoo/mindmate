import os
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from proactive.policy import candidate, task_version
from proactive.runtime import ProactiveRuntime
from server.exhibition_api import create_router
from server.proactive_api import create_router as proactive_router
from server.future_tasks import FutureTaskResponse

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.getenv("MINDMATE_TEST_DATABASE_URL"), "explicit TEMP fixture")
class ExhibitionTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
        db = psycopg.connect(os.environ["MINDMATE_TEST_DATABASE_URL"], row_factory=dict_row)
        self.addCleanup(db.close)
        self.db = db
        db.execute("CREATE TEMP TABLE users(user_id TEXT PRIMARY KEY)")
        db.execute("CREATE TEMP TABLE raw_sessions(session_id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO users VALUES ('demo'),('personal')")
        db.execute("INSERT INTO raw_sessions VALUES ('existing')")
        for migration in ("001_future_tasks","002_proactive","003_reminder_receipts","008_exhibition_task","008_exhibition_task","010_task_notices"):
            ddl = (ROOT/"server/migrations"/(migration+".sql")).read_text(encoding="utf-8")
            db.execute(ddl.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE IF NOT EXISTS"))
        events_ddl=(ROOT/"server/migrations/009_immediate_tasks.sql").read_text(encoding="utf-8").split(
            "INSERT INTO session_task_processing",1)[0]
        db.execute(events_ddl.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE IF NOT EXISTS"))
        self.env = patch.dict(os.environ, {"MINDMATE_EXHIBITION_USER_ID":"demo"})
        self.env.start(); self.addCleanup(self.env.stop)
        settings = {"timezone":"Asia/Seoul", "enabled":True,
                    "windows":[{"day":day,"start":"00:00","end":"24:00"} for day in range(7)]}
        db.execute("INSERT INTO proactive_settings VALUES('demo',%s,1)",(Jsonb(settings),))
        # Heartbeat comparisons use the API host clock; the test DB can run in WSL.
        db.execute("INSERT INTO proactive_devices(user_id,device_id,name,last_seen_at) VALUES('demo','pi','pi',%s)",
                   (datetime.now(timezone.utc)-timedelta(seconds=1),))
        @contextmanager
        def conn():
            with db.transaction():
                yield db
        def auth(user_id: str,x_api_key: str=Header(default="")):
            if user_id+"-test"!=x_api_key: raise HTTPException(401,"invalid")
        app = FastAPI()
        app.include_router(create_router(conn,auth))
        app.include_router(proactive_router(conn,auth))
        self.client=TestClient(app,headers={"X-API-Key":"demo-test"})
        self.addCleanup(self.client.close)
        self.path="/users/demo/exhibition/reminders"

    def state(self):
        r=self.client.get(self.path);self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def act(self,action,**changes):
        fields={"action":action,"version":self.state()["version"],"confirm":True}
        fields.update(changes)
        return self.client.post(self.path,json=fields)

    def task(self):
        return self.db.execute("SELECT * FROM future_tasks WHERE source_session_id IS NULL").fetchone()

    def test_account_and_confirmation(self):
        personal=self.path.replace("demo","personal")
        self.assertEqual(self.client.get(personal).status_code,401)
        self.assertEqual(self.client.get(personal,headers={"X-API-Key":"personal-test"}).json(),{"enabled":False})
        body={"action":"reset","confirm":True,"version":"a"*64}
        self.assertEqual(self.client.post(personal,json=body,headers={"X-API-Key":"personal-test"}).status_code,403)
        for fields in ({"title":"x","confirm":False},{"title":" "},{"title":"x","confirm":1}):
            self.assertEqual(self.act("prepare",**fields).status_code,422)
        self.assertIsNone(self.task())
        with patch.dict(os.environ,{"MINDMATE_EXHIBITION_USER_ID":""}):
            self.assertFalse(self.state()["enabled"])

    def test_prepare_consume_reset_reclaim_and_no_duplicate_session(self):
        original=self.state()["version"]
        self.assertEqual(self.act("prepare",title="테스트 일정").status_code,200)
        self.assertEqual(self.act("prepare",title="테스트 일정",version=original).status_code,409)
        task=self.task();FutureTaskResponse.model_validate(task)
        self.assertIsNone(task["source_session_id"])
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM raw_sessions").fetchone()["n"],1)
        def claim():
            snap=self.client.get("/users/demo/proactive-snapshot").json()
            c=snap["candidates"][0]
            self.assertFalse(c["attempted"])
            r=self.client.post("/users/demo/reminder-claims",json={"device_id":"pi","task_id":c["task_id"],
                      "version":c["version"],"settings_version":snap["settings"]["settings_version"]})
            self.assertEqual(r.status_code,200,r.text)
            return r.json()["delivery_id"]
        d=claim()
        self.assertTrue(self.state()["busy"])
        self.assertEqual(self.act("reset").status_code,409)
        for state in ("playing","completed"):
            r=self.client.post("/users/demo/reminder-deliveries/"+d,json={"device_id":"pi","status":state})
            self.assertEqual(r.status_code,200,r.text)
        self.assertIsNone(self.task())
        self.assertEqual(self.client.post("/users/demo/reminder-deliveries/"+d+"/received").status_code,200)
        self.assertEqual(self.state()["used_count"],1)
        token=self.state()["version"]
        r=self.act("reset",version=token); self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["restored"],1)
        self.assertEqual(self.state()["used_count"],0)
        self.assertEqual(self.client.post("/users/demo/reminder-deliveries/"+d+"/received").status_code,404)
        d2=claim();self.assertNotEqual(d,d2)
        self.assertEqual(self.act("reset",version=token).status_code,409)
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM reminder_deliveries").fetchone()["n"],1)

    def make_task(self,user,day,flag=False):
        return self.db.execute("""INSERT INTO future_tasks
          (user_id,source_session_id,source_turn_index,source_quote,source_key,title,due_date,
          timezone,time_precision,needs_clarification,delete_after_delivery)
          VALUES(%s,'existing',0,'evidence',%s,'fixture',%s,'Asia/Seoul','date',TRUE,%s) RETURNING *""",
          (user,day.isoformat(),day,flag)).fetchone()

    def record(self,task):
        self.db.execute("""INSERT INTO reminder_deliveries (delivery_id,user_id,task_id,original_task_id,
            task_version,device_id,title,status) VALUES(%s,%s,%s,%s,%s,'pi','fixture','completed')""",
            (str(task["task_id"]),task["user_id"],task["task_id"],task["task_id"],task_version(task)))

    def test_restore_real_current_alarms_and_keep_unrelated_rows(self):
        today = self.db.execute("SELECT (NOW() AT TIME ZONE 'Asia/Seoul')::date AS d").fetchone()["d"]
        current=self.make_task("demo",today,True)
        old=self.make_task("demo",date(2020,1,2))
        personal=self.make_task("personal",today)
        for t in (current,old,personal):self.record(t)
        s=self.state();self.assertEqual(s["used_count"],1);self.assertEqual(s["outside_window_count"],1)
        self.assertEqual(self.act("reset").status_code,200)
        left=self.db.execute("SELECT task_id FROM reminder_deliveries").fetchall()
        self.assertEqual({x["task_id"] for x in left},{old["task_id"],personal["task_id"]})
        self.assertEqual(self.act("reset").json()["restored"],0)
        self.assertEqual(self.db.execute("SELECT revision FROM future_tasks WHERE task_id=%s",(personal["task_id"],)).fetchone()["revision"],0)

    def test_dedicated_exhibit_reopens_after_date_or_completion(self):
        self.act("prepare",title="표준 체험"); t=self.task()
        self.db.execute("UPDATE future_tasks SET status='completed',due_date='2020-01-02' WHERE task_id=%s",(t["task_id"],))
        self.assertTrue(self.state()["needs_schedule"])
        self.assertEqual(self.act("reset").status_code,200)
        self.assertEqual(self.task()["title"],t["title"])
        self.assertIsNotNone(candidate(self.task(),datetime.now(timezone.utc)))
        self.assertFalse(self.state()["needs_schedule"])


class CooldownTests(unittest.IsolatedAsyncioTestCase):
    async def test_clear_only_on_a_new_round(self):
        now=datetime.now(timezone.utc)
        settings={"enabled":False,"timezone":"Asia/Seoul","windows":[],"settings_version":1}
        snap={"candidates":[],"server_time":now.isoformat(),"settings":settings}
        api=SimpleNamespace(snapshot=AsyncMock(return_value=snap))
        runtime=ProactiveRuntime(api,None,None,None,clock=lambda:5)
        runtime.cooldown_until=90
        await runtime.refresh()
        self.assertEqual(runtime.cooldown_until,90)
        settings["exhibition_reset_id"]="round1"
        await runtime.refresh()
        self.assertEqual(runtime.cooldown_until,0)
        runtime.cooldown_until=88;settings["settings_version"]=2
        await runtime.refresh()
        self.assertEqual(runtime.cooldown_until,88)
