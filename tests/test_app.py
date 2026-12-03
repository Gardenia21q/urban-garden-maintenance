"""Acceptance tests for the application skeleton (T-FND-02)."""

import os
import unittest
from unittest.mock import patch

from garden_app import create_app


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app("acceptance")
        self.client = self.app.test_client()

    def test_profiles_use_separate_template_settings_and_disable_debugging(self):
        with patch.dict(os.environ, {"GARDEN_ENV": "development"}):
            development = create_app()
            acceptance = create_app("acceptance")
        self.assertTrue(development.config["TEMPLATES_AUTO_RELOAD"])
        self.assertFalse(acceptance.config["TEMPLATES_AUTO_RELOAD"])
        self.assertFalse(development.debug)
        self.assertFalse(acceptance.debug)

    def test_invalid_profile_does_not_expose_input(self):
        with patch.dict(os.environ, {"GARDEN_ENV": "private-configuration"}):
            with self.assertRaisesRegex(ValueError, "development or acceptance") as result:
                create_app()
        self.assertNotIn("private-configuration", str(result.exception))

    def test_health_returns_process_status_without_database_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            client = create_app().test_client()
            response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok"})

    def test_home_uses_chinese_html_layout_and_static_stylesheet(self):
        response = self.client.get("/")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/html")
        self.assertIn('<html lang="zh-CN">', html)
        self.assertIn("城市园林绿化智慧养护系统", html)
        self.assertIn('href="/health"', html)
        self.assertIn('href="/static/site.css"', html)
        with self.client.get("/static/site.css") as stylesheet:
            self.assertEqual(stylesheet.status_code, 200)
            self.assertEqual(stylesheet.mimetype, "text/css")

    def test_html_404_shows_request_id_and_home_link(self):
        response = self.client.get("/missing")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 404)
        self.assertIn("找不到所请求的页面", html)
        self.assertIn(response.headers["X-Request-ID"], html)
        self.assertIn("返回首页", html)

    def test_api_404_matches_error_contract(self):
        response = self.client.get("/api/v1/missing")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.get_json(),
            {
                "code": "NOT_FOUND",
                "message": "找不到所请求的页面。",
                "requestId": response.headers["X-Request-ID"],
            },
        )

    def test_method_error_preserves_allow_header(self):
        response = self.client.post("/health")
        self.assertEqual(response.status_code, 405)
        self.assertIn("GET", response.headers["Allow"].split(", "))

    def test_unexpected_errors_do_not_expose_details_in_response_or_logs(self):
        detail = "mysql+pymysql://probe:synthetic-password@db.invalid/internal"

        @self.app.get("/failure")
        @self.app.get("/api/v1/failure")
        def fail():
            raise RuntimeError(detail)

        for path, mimetype in (("/failure", "text/html"), ("/api/v1/failure", "application/json")):
            with self.subTest(path=path), self.assertLogs(self.app.logger, level="ERROR") as logs:
                response = self.client.get(path)
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.mimetype, mimetype)
                self.assertNotIn("synthetic-password", response.get_data(as_text=True))
                self.assertNotIn("db.invalid", response.get_data(as_text=True))
                self.assertIn(response.headers["X-Request-ID"], logs.output[0])
                self.assertNotIn(detail, logs.output[0])
                if mimetype == "application/json":
                    self.assertEqual(response.get_json()["code"], "INTERNAL_SERVER_ERROR")


if __name__ == "__main__":
    unittest.main()
