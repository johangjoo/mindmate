"""Wake cache, profile/preset triggers and account isolation. No paid requests."""
from contextlib import contextmanager
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from server.instruction_api import create_router as instructions
from server.profile_api import create_router as profiles
from server.wake_api import WakeProfiles

MIGRATIONS = Path(__file__).resolve().parents[1] / "server" / "migrations"
SYNC = "/users/u/wake-phrases/sync"
PROFILE = "/users/u/profile"


def auth(user_id: str, x_api_key: str = Header(default="")):
    if x_api_key != "mock-" + user_id:
        raise HTTPException(401)


def client(service):
    app = FastAPI()
    app.include_router(service.router(auth))
    app.include_router(profiles(service.get_conn, auth, on_rename=service.warm))
    app.include_router(instructions(service.get_conn, auth, AsyncMock(), on_rename=service.warm))
    return TestClient(app, headers={"X-API-Key": "mock-u"})


class WakeApiTests(TestCase):
    def test_another_key_cannot_read_or_generate(self):
        db, generate = Mock(), AsyncMock()
        with client(WakeProfiles(db, generate)) as api:
            for key in ("", "mock-v"):
                self.assertEqual(api.post(SYNC, headers={"X-API-Key": key}).status_code, 401)
        db.assert_not_called()
        generate.assert_not_called()

    def test_unsupported_name_is_not_sent(self):
        @contextmanager
        def connection():
            conn = Mock()
            conn.execute.return_value.fetchone.return_value = {"robot_name": "AI"}
            yield conn
            conn.execute.assert_called_once()

        generate = AsyncMock()
        with client(WakeProfiles(connection, generate)) as api:
            r = api.post(SYNC, json={"robot_name": "형주"})
            self.assertEqual(r.json(), dict(user_id="u", robot_name="AI", status="unsupported", aliases=[]))
            self.assertEqual(r.headers["cache-control"], "private, no-store")
        generate.assert_not_called()


@skipUnless(os.getenv("MINDMATE_TEST_DATABASE_URL"), "opt-in TEMP-table PostgreSQL tests")
class WakeCacheTests(TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row

        db = psycopg.connect(os.environ["MINDMATE_TEST_DATABASE_URL"], row_factory=dict_row)
        self.addCleanup(db.close)
        self.addCleanup(db.rollback)
        db.execute("SET LOCAL search_path TO pg_temp, pg_catalog")
        db.execute("""CREATE TEMP TABLE users (
            user_id TEXT PRIMARY KEY, robot_name TEXT, user_name TEXT, persona TEXT);
            INSERT INTO users VALUES ('u','형 주','a','p'),('v','형주','b','q')""")
        for filename in ("012_instruction_presets.sql", "013_instruction_documents.sql", "015_wake_phrases.sql"):
            sql = (MIGRATIONS / filename).read_text("utf8").replace("VECTOR(1536)", "public.vector(1536)")
            sql = sql.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE IF NOT EXISTS")
            db.execute(sql)
            db.execute(sql)
        self.assertTrue(db.execute("""SELECT relpersistence='t' AND relnamespace=pg_my_temp_schema() AS ok
            FROM pg_class WHERE oid='robot_wake_phrases'::regclass""").fetchone()["ok"])

        @contextmanager
        def connection():
            with db.transaction():
                yield db

        self.db = db
        self.generate = AsyncMock(return_value=["형쥬야"])
        self.service = WakeProfiles(connection, self.generate)
        self.api = client(self.service)
        self.addCleanup(self.api.close)

    def edit(self, name):
        version = self.api.get(PROFILE).json()["version"]
        r = self.api.patch(PROFILE, json=dict(robot_name=name, user_name="a", persona="p",
                                              expected_version=version))
        self.assertEqual(r.status_code, 200)

    def test_initial_sync_uses_db_name_and_isolates_cache(self):
        r = self.api.post(SYNC, json={"robot_name": "진석"})
        self.assertEqual(r.json()["status"], "pending")
        self.assertEqual(self.api.post(SYNC).json(), dict(user_id="u", robot_name="형 주",
                                                          aliases=["형쥬야"], status="ready"))
        self.generate.assert_awaited_once_with("형주")
        self.generate.return_value = []
        for status in ("pending", "ready", "ready"):
            data = self.api.post("/users/v/wake-phrases/sync", headers={"X-API-Key":"mock-v"}).json()
            self.assertEqual((data["status"], data["aliases"]), (status, []))
        self.assertEqual(self.generate.await_count, 2)
        self.db.execute("DELETE FROM users WHERE user_id='u'")
        self.assertEqual(self.db.execute("SELECT user_id FROM robot_wake_phrases").fetchall(), [{"user_id":"v"}])

    def test_renames_precompute_and_reuse_without_altering_profile_contract(self):
        self.edit("형 주")
        self.generate.assert_not_called()
        self.generate.return_value = ["진서기"]
        self.edit("진석")
        self.generate.assert_awaited_once_with("진석")
        self.assertEqual(self.api.post(SYNC).json()["aliases"], ["진서기"])
        self.edit("other")
        self.assertEqual(self.api.post(SYNC).json()["aliases"], [])
        self.edit("진 석")
        self.assertEqual(self.api.post(SYNC).json()["aliases"], ["진서기"])
        self.assertNotIn("aliases", self.api.get(PROFILE).json())
        self.generate.assert_awaited_once()

    def test_saved_preset_only_warms_on_application(self):
        path = "/users/u/instructions"
        entry = dict(title="demo", robot_name="진석", user_name="u", purpose="test", additional="", persona="p")
        item = self.api.post(path, json=entry).json()
        self.generate.assert_not_called()
        url = f"{path}/{item['id']}/apply"
        self.assertEqual(self.api.post(url, json={"expected_version":"0"*64}).status_code, 409)
        self.generate.assert_not_called()
        for _ in range(2):
            version = self.api.get(PROFILE).json()["version"]
            self.assertEqual(self.api.post(url, json={"expected_version":version}).status_code, 200)
        self.generate.assert_awaited_once_with("진석")

    def test_failure_cooldown_and_retry(self):
        self.generate.side_effect = TimeoutError()
        self.edit("진석")
        for _ in range(2):
            self.assertEqual(self.api.post(SYNC).json()["status"], "unavailable")
        self.generate.assert_awaited_once()
        self.db.execute("UPDATE robot_wake_phrases SET retry_after=now()-interval '1 second'")
        self.generate.side_effect = None
        self.generate.return_value = ["진서기"]
        self.assertEqual(self.api.post(SYNC).json()["status"], "pending")
        self.assertEqual(self.api.post(SYNC).json()["aliases"], ["진서기"])
        self.assertEqual(self.generate.await_count, 2)

    def test_late_old_name_and_expired_worker_cannot_override_current_result(self):
        name, lease = self.service._claim("u")
        self.assertIsNone(self.service._claim("u"))
        self.assertEqual(self.api.post(SYNC).json()["status"], "pending")
        self.db.execute("UPDATE robot_wake_phrases SET retry_after=now()-interval '1 second'")
        current = self.service._claim("u")
        self.service._finish("u", *current, ["형쥬야"])
        self.generate.return_value = ["진서기"]
        self.edit("진석")
        self.service._finish("u", name, lease, [])
        self.assertEqual(self.api.post(SYNC).json()["aliases"], ["진서기"])
        self.edit("형주")
        self.assertEqual(self.api.post(SYNC).json()["aliases"], ["형쥬야"])
