"""T-AUTH-01 authentication and session lifecycle tests."""

from datetime import UTC, datetime, timedelta
import os
import unittest

from sqlalchemy import text

from garden_app import create_app
from garden_app.auth import CSRF_COOKIE, SESSION_COOKIE
from tests.fixtures import FixtureClock, fixture_engine, seed_accounts


@unittest.skipUnless(os.getenv("GARDEN_TEST_MYSQL") == "1", "requires isolated MySQL runner")
class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.engine = fixture_engine()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.clear_synthetic_accounts)
        with self.engine.begin() as connection:
            self.password = seed_accounts(connection)
        self.clock = FixtureClock(datetime(2026, 12, 2, tzinfo=UTC))
        self.app = create_app("acceptance", clock=self.clock)
        self.client = self.app.test_client()

    def clear_synthetic_accounts(self):
        with self.engine.begin() as connection:
            for name in ("auth_session", "user_role", "user_account"):
                connection.exec_driver_sql(f"DELETE FROM {name}")
        app = getattr(self, "app", None)
        app_engine = app.extensions.get("database_engine") if app else None
        if app_engine:
            app_engine.dispose()

    def api_login(self, password=None):
        csrf = self.client.get("/api/v1/auth/csrf").get_json()["csrfToken"]
        return self.client.post(
            "/api/v1/auth/login",
            json={"username": "test_public_a", "password": self.password if password is None else password},
            headers={"X-CSRF-Token": csrf},
        )

    def lock_status(self):
        with self.engine.connect() as connection:
            return connection.execute(text(
                "SELECT failed_login_count,lock_expires_at FROM user_account "
                "WHERE username='test_public_a'"
            )).one()

    def test_lockout_fifth_failure_and_fifteen_minute_boundary(self):
        for _ in range(4):
            self.assertEqual(self.api_login("invalid-value").status_code, 401)
        self.assertEqual(tuple(self.lock_status()), (4, None))
        self.assertEqual(self.api_login("invalid-value").status_code, 401)
        failures, locked_until = self.lock_status()
        self.assertEqual(failures, 5)
        self.assertEqual(locked_until, self.clock.current.replace(tzinfo=None) + timedelta(minutes=15))
        self.clock.advance(timedelta(minutes=14, seconds=59))
        self.assertEqual(self.api_login().status_code, 401)
        self.clock.advance(timedelta(seconds=1))
        self.assertEqual(self.api_login().status_code, 200)
        self.assertEqual(tuple(self.lock_status()), (0, None))

    def test_activity_refreshes_idle_limit_then_revokes_expired_session(self):
        response = self.api_login()
        self.assertEqual(response.status_code, 200)
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.clock.advance(timedelta(minutes=29))
        self.assertEqual(self.client.get("/api/v1/me").get_json()["roles"], ["公众用户"])
        self.clock.advance(timedelta(minutes=30))
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)

    def test_logout_rejects_missing_csrf_and_revokes_old_cookie(self):
        self.assertEqual(self.api_login().status_code, 200)
        original = self.client.get_cookie(SESSION_COOKIE).value
        self.assertEqual(self.client.post("/api/v1/auth/logout").status_code, 403)
        csrf = self.client.get_cookie(CSRF_COOKIE).value
        response = self.client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.client.get_cookie(SESSION_COOKIE))
        self.client.set_cookie(SESSION_COOKIE, original)
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)

    def test_html_login_and_logout_use_html_form_endpoints(self):
        page = self.client.get("/auth/login").get_data(as_text=True)
        self.assertIn('action="/auth/login"', page)
        response = self.client.post("/auth/login", data={
            "username": "test_public_a",
            "password": self.password,
            "csrf_token": self.client.get_cookie(CSRF_COOKIE).value,
        })
        self.assertEqual(response.status_code, 303)
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn('action="/auth/logout"', home)
        response = self.client.post("/auth/logout", data={
            "csrf_token": self.client.get_cookie(CSRF_COOKIE).value,
        })
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.client.get("/api/v1/me").status_code, 401)

    def test_set_cookie_does_not_store_raw_session_token_in_database(self):
        self.assertEqual(self.api_login().status_code, 200)
        token = self.client.get_cookie(SESSION_COOKIE).value
        with self.engine.connect() as connection:
            stored = connection.execute(text("SELECT token_hash FROM auth_session")).scalar_one()
        self.assertNotIn(token.encode("ascii"), stored)
        self.assertEqual(len(stored), 32)
