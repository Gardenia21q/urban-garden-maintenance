"""Check view-only access with isolated MySQL reporting users."""

import os
import secrets
import shutil
import subprocess
import unittest

from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import DBAPIError

from garden_app import create_app
from tests.fixtures import fixture_engine


@unittest.skipUnless(os.getenv("GARDEN_TEST_MYSQL") == "1", "requires isolated MySQL runner")
class CourseViewTests(unittest.TestCase):
    def test_empty_demo_initializes_once_and_accounts_can_sign_in(self):
        engine = fixture_engine()
        app = create_app("acceptance")
        app.config["GARDEN_DISTRICT_NAME"] = "演示测试区"

        def cleanup():
            with engine.begin() as connection:
                for table in ("auth_session", "adoption_target", "irrigation_facility", "green_space",
                              "user_role", "user_account", "maintenance_team", "maintenance_unit",
                              "plant_species", "pest_species", "material", "pesticide"):
                    connection.exec_driver_sql(f"DELETE FROM {table}")
            engine.dispose()
            if "database_engine" in app.extensions:
                app.extensions["database_engine"].dispose()

        self.addCleanup(cleanup)
        runner = app.test_cli_runner()
        password = "synthetic-demo-fixture"
        first = runner.invoke(args=["seed-demo"], input=f"{password}\n{password}\n")
        self.assertEqual(first.exit_code, 0, (first.output, first.exception))
        self.assertIn("demo_institution", first.output)
        second = runner.invoke(args=["seed-demo"], input=f"{password}\n{password}\n")
        self.assertNotEqual(second.exit_code, 0)
        client = app.test_client()
        csrf = client.get("/api/v1/auth/csrf").json["csrfToken"]
        signed_in = client.post("/api/v1/auth/login", headers={"X-CSRF-Token": csrf},
                                json={"username": "demo_institution", "password": password})
        self.assertEqual(signed_in.status_code, 200)
        self.assertIn("业务操作", client.get("/").get_data(as_text=True))
        self.assertEqual(client.get("/operations").status_code, 200)
        with engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM user_account")).scalar_one(), 8)

    def test_report_user_can_read_allowed_view_but_cannot_read_application_table(self):
        fixture = fixture_engine()
        fixture.dispose()
        username = "course_view_reader"
        password = secrets.token_hex(24)
        mysql = shutil.which("mysql")
        self.assertIsNotNone(mysql)
        cmd = [mysql, "--no-defaults", "--protocol=MEMORY", "--user=root",
               f"--shared-memory-base-name={os.environ['GARDEN_TEST_MYSQL_SHARED']}"]
        env = dict(os.environ, MYSQL_PWD=os.environ["GARDEN_DB_PASSWORD"])

        def as_root(sql):
            result = subprocess.run(cmd, input=sql.encode("ascii"), env=env, capture_output=True, timeout=12)
            self.assertEqual(result.returncode, 0, "Could not configure an isolated reporting user")

        allowed = {
            "v_resource_grades": ("district_name", "maintenance_grade", "space_count", "area_m2"),
            "v_work_team_queue": ("work_order_id", "maintenance_team_id", "green_space_id",
                                  "order_status", "dispatched_at", "due_at"),
            "v_pest_pending_review": ("pest_monitoring_id", "green_space_id", "plant_species_id",
                                      "pest_species_id", "severity", "observed_at"),
            "v_irrigation_open_repairs": ("facility_inspection_id", "irrigation_facility_id",
                                          "green_space_id", "inspected_at"),
            "v_public_adoption": ("target_type", "target_id", "display_name", "effective_start_date",
                                  "effective_end_date", "fulfillment_cycle"),
        }
        grants = "".join(f"GRANT SELECT ON garden_maintenance.{view} TO '{username}'@'127.0.0.1';"
                         for view in allowed)
        as_root(f"CREATE USER '{username}'@'127.0.0.1' IDENTIFIED BY '{password}';" + grants)
        url = URL.create("mysql+pymysql", username=username, password=password, host="127.0.0.1",
                         port=int(os.environ["GARDEN_DB_PORT"]), database="garden_maintenance")
        reader = create_engine(url)
        try:
            with reader.connect() as connection:
                for view, columns in allowed.items():
                    with self.subTest(allowed=view):
                        self.assertEqual(tuple(connection.execute(text(f"SELECT * FROM {view} LIMIT 0")).keys()), columns)
                for forbidden in ("green_space", "work_order", "pest_monitoring", "facility_inspection",
                                  "adoption_application", "v_adoption_fulfillment", "public_feedback"):
                    with self.subTest(forbidden=forbidden):
                        with self.assertRaises(DBAPIError) as denied:
                            connection.execute(text(f"SELECT * FROM {forbidden}"))
                        self.assertEqual(denied.exception.orig.args[0], 1142)
        finally:
            reader.dispose()
            as_root(f"DROP USER '{username}'@'127.0.0.1';")
