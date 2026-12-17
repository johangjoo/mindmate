import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from server.pilot_realtime import create_router


class ProfileListTests(unittest.TestCase):
    @patch("server.main.get_conn")
    def test_anonymous_never_queries_profiles(self, db):
        from server.main import app
        self.assertEqual(TestClient(app).get("/users").status_code, 401)
        db.assert_not_called()

    @patch("server.main.get_conn")
    def test_key_scopes_query_and_is_not_returned(self, db):
        from server.main import app
        conn = db.return_value.__enter__.return_value
        row = dict.fromkeys("age birth_date persona robot_name job living_info location habit".split())
        row.update(user_id="tester", user_name="tester", api_key="synthetic-key",
                   created_at="2026-11-29T00:00:00Z")
        conn.execute.return_value.fetchall.return_value = [row]
        result = TestClient(app).get("/users", headers={"X-API-Key": "synthetic-key"})
        self.assertEqual(result.status_code, 200)
        sql, args = conn.execute.call_args.args
        self.assertIn("WHERE api_key = %s", sql)
        self.assertEqual(args, ("synthetic-key",))
        self.assertNotIn("api_key", result.json()[0])
        self.assertIn("no-store", result.headers["cache-control"])


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.conn = Mock()
        def auth(user_id: str):
            if user_id != "tester":
                raise HTTPException(401)
        app = FastAPI()
        app.include_router(create_router(lambda: nullcontext(self.conn), auth))
        self.client = TestClient(app)
        self.key = patch.dict("os.environ", OPENAI_API_KEY="fake-server-key")
        self.key.start()
        self.addCleanup(self.key.stop)

    def request(self, name="tester"):
        return self.client.post(f"/users/{name}/realtime/client-secret")

    @patch("server.pilot_realtime.httpx.post")
    def test_auth_before_issue(self, mint):
        self.assertEqual(self.request("other").status_code, 401)
        mint.assert_not_called()

    @patch("server.pilot_realtime.httpx.post")
    def test_not_enrolled_or_over_limit(self, mint):
        for enabled, status in [(None, 403), ({"user_id": "tester"}, 429)]:
            self.conn.execute.return_value.fetchone.side_effect = [None, enabled]
            self.assertEqual(self.request().status_code, status)
        mint.assert_not_called()

    @patch("server.pilot_realtime.httpx.post")
    def test_ephemeral_fields_only(self, mint):
        mint.return_value.json.return_value = dict(value="test-ephemeral", expires_at=100,
                                                  session={"private": "not-returned"})
        r = self.request()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"value": "test-ephemeral", "expires_at": 100})
        self.assertIn("no-store", r.headers["cache-control"])
        self.assertEqual(mint.call_args.kwargs["json"]["expires_after"]["seconds"], 30)

    @patch("server.pilot_realtime.httpx.post", side_effect=httpx.ConnectError("redacted"))
    def test_fail_closed(self, mint):
        self.assertEqual(self.request().status_code, 502)
