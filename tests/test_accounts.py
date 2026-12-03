"""T-AUTH-03 account management and object scope."""

import os
import unittest
from unittest.mock import patch
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

from PIL import Image

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import NotFound

from garden_app import create_app
from garden_app.access import require_work_order_scope
from garden_app.attachments import claim_attachment
from garden_app.audit import record_event
from garden_app.auth import CSRF_COOKIE
from tests.fixtures import fixture_engine, seed_accounts


@unittest.skipUnless(os.getenv("GARDEN_TEST_MYSQL") == "1", "requires isolated MySQL runner")
class AccountTests(unittest.TestCase):
    def setUp(self):
        self.engine = fixture_engine()
        self.app = create_app("acceptance")
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.clear_accounts)
        with self.engine.begin() as c:
            self.password = seed_accounts(c)

    def clear_accounts(self):
        with self.engine.begin() as c:
            for table in ("inventory_movement", "audit_event", "auth_session", "user_role", "user_account"):
                c.exec_driver_sql(f"DELETE FROM {table}")
        engine = self.app.extensions.get("database_engine")
        if engine:
            engine.dispose()

    def login(self, username):
        client = self.app.test_client()
        csrf = client.get("/api/v1/auth/csrf").get_json()["csrfToken"]
        response = client.post(
            "/api/v1/auth/login", headers={"X-CSRF-Token": csrf},
            json={"username": username, "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.get_json())
        return client

    def test_administration_blocks_unauthorized_roles_and_disabled_sessions(self):
        public = self.login("test_public_a")
        self.assertEqual(public.get("/api/v1/admin/accounts").status_code, 403)
        admin = self.login("test_admin")
        index = admin.get("/api/v1/admin/accounts").get_json()["items"]
        self.assertFalse(any("password_hash" in account for account in index))
        with self.engine.connect() as c:
            role = str(c.execute(text("SELECT role_id FROM role WHERE role_name='植保技术员'")).scalar_one())
        csrf = {"X-CSRF-Token": admin.get_cookie(CSRF_COOKIE).value}
        added = admin.post("/api/v1/admin/accounts", headers=csrf,
                           json={"username": "test_added", "password": self.password, "roleIds": [role]})
        self.assertEqual(added.status_code, 201, added.get_json())
        identifier = added.get_json()["userAccountId"]
        assigned = admin.put(f"/api/v1/admin/accounts/{identifier}/roles",
                             headers=csrf, json={"roleIds": [role]})
        self.assertEqual(assigned.status_code, 200)
        created = self.login("test_added")
        self.assertEqual(created.get("/api/v1/me").get_json()["roles"], ["植保技术员"])
        self.assertEqual(admin.post(f"/api/v1/admin/accounts/{identifier}/disable", headers=csrf).status_code, 200)
        self.assertEqual(created.get("/api/v1/me").status_code, 401)
        with self.engine.connect() as c:
            actions = c.execute(text("SELECT action_type FROM audit_event ORDER BY audit_event_id")).scalars().all()
        self.assertEqual(actions, ["CREATE", "ROLE_ASSIGN", "DISABLE"])

    def test_crew_can_access_only_its_assigned_work_orders(self):
        with self.engine.connect() as c, c.begin() as transaction:
            unit = c.execute(text("INSERT INTO maintenance_unit(unit_name) VALUES ('synthetic')")).lastrowid
            green = c.execute(text(
                "INSERT INTO green_space(name,space_type,area_m2,district_name,maintenance_grade,"
                "center_longitude,center_latitude,established_year,maintenance_unit_id) "
                "VALUES ('synthetic','PARK',1,'test','FIRST',116,40,2020,:unit)"
            ), {"unit": unit}).lastrowid
            teams, orders = [], []
            for suffix in ("a", "b"):
                team = c.execute(text("INSERT INTO maintenance_team(team_name) VALUES (:name)"),
                                 {"name": f"synthetic {suffix}"}).lastrowid
                teams.append(team)
                order = c.execute(text(
                    "INSERT INTO work_order(green_space_id,maintenance_team_id,work_type,due_at) "
                    "VALUES (:green,:team,'PRUNE','2026-12-03 00:00:00')"
                ), {"green": green, "team": team}).lastrowid
                orders.append(order)
            for i in (0, 1):
                identity = {"roles": ["养护班组长"], "maintenanceTeamId": str(teams[i])}
                require_work_order_scope(c, orders[i], identity)
                with self.assertRaises(NotFound):
                    require_work_order_scope(c, orders[1 - i], identity)
            transaction.rollback()

    def test_bootstrap_provisions_only_the_first_administrator(self):
        with self.engine.begin() as c:
            removed = c.execute(text(
                "DELETE ur FROM user_role ur JOIN role r USING (role_id) WHERE r.role_name='系统管理员'"
            ))
            self.assertEqual(removed.rowcount, 1)
        runner = self.app.test_cli_runner()
        command = ["bootstrap-admin", "--username", "test_bootstrap"]
        entered = f"{self.password}\n{self.password}\n"
        first = runner.invoke(args=command, input=entered)
        self.assertEqual(first.exit_code, 0, first.output)
        second = runner.invoke(args=command, input=entered)
        self.assertNotEqual(second.exit_code, 0)
        self.assertIn("already assigned", second.output)
        user = self.login("test_bootstrap").get("/api/v1/me").get_json()
        self.assertEqual(user["roles"], ["系统管理员"])

    def test_audit_queries_separate_account_and_city_business_scope(self):
        with self.engine.begin() as c:
            account = c.execute(text(
                "SELECT user_account_id FROM user_account WHERE username='test_admin'"
            )).scalar_one()
            for kind, identifier in (("user_account", account), ("work_order", 99)):
                record_event(c, operator_id=account, occurred_at=datetime.now(UTC),
                             action="UPDATE", object_type=kind, object_id=identifier,
                             changes={"password": "synthetic-secret"})
        path = "/api/v1/admin/audit-events"
        for username, expected, forbidden in (
            ("test_admin", "user_account", "work_order"),
            ("test_institution", "work_order", "user_account"),
        ):
            client = self.login(username)
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual([item["objectType"] for item in response.get_json()["items"]], [expected])
            self.assertNotIn("synthetic-secret", response.get_data(as_text=True))
            self.assertEqual(client.get(path, query_string={"objectType": forbidden}).status_code, 403)
        self.assertEqual(self.login("test_public_a").get(path).status_code, 403)

    def test_public_registration_is_atomic_and_rejects_role_inputs(self):
        client = self.app.test_client()
        path = "/api/v1/auth/register"
        credentials = {"username": "test_registered", "password": self.password}
        csrf = client.get("/api/v1/auth/csrf").get_json()["csrfToken"]
        headers = {"X-CSRF-Token": csrf}
        self.assertEqual(client.post(path, json=credentials).status_code, 403)
        self.assertEqual(client.post(path, json=credentials | {"roleIds": ["1"]}, headers=headers).status_code, 422)
        created = client.post(path, json=credentials, headers=headers)
        self.assertEqual(created.status_code, 201, created.get_json())
        self.assertEqual(client.post(path, json=credentials, headers=headers).status_code, 409)
        user = self.login("test_registered").get("/api/v1/me").get_json()
        self.assertEqual(user["roles"], ["公众用户"])
        self.assertEqual(user["userAccountId"], created.get_json()["userAccountId"])
        with self.engine.connect() as c:
            self.assertEqual(c.execute(text(
                "SELECT COUNT(*) FROM user_account WHERE username='test_registered'"
            )).scalar_one(), 1)
            self.assertEqual(c.execute(text(
                "SELECT action_type FROM audit_event WHERE operator_user_account_id=:id"
            ), {"id": user["userAccountId"]}).scalar_one(), "REGISTER")

    def test_html_registration_returns_to_login(self):
        client = self.app.test_client()
        self.assertIn("/auth/register", client.get("/auth/login").get_data(as_text=True))
        response = client.get("/auth/register")
        self.assertIn('action="/auth/register"', response.get_data(as_text=True))
        data = {"username": "test_form", "password": self.password, "csrf_token": client.get_cookie(CSRF_COOKIE).value}
        result = client.post("/auth/register", data=data)
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.location, "/auth/login")
        self.assertEqual(self.login("test_form").get("/api/v1/me").get_json()["roles"], ["公众用户"])

    def test_attachment_only_reaches_authorized_users_after_commit(self):
        owner = self.login("test_public_a")
        other = self.login("test_public_b")
        url = "/api/v1/attachments"
        identity = owner.get("/api/v1/me").get_json()
        headers = {"X-CSRF-Token": owner.get_cookie(CSRF_COOKIE).value}
        directory = Path(os.environ["GARDEN_TEST_ATTACHMENT_DIR"])
        with self.engine.begin() as c:
            feedback = c.execute(text(
                "INSERT INTO public_feedback(reporter_name,contact_info,feedback_type,location_description,submitted_at) "
                "VALUES ('synthetic','synthetic','FACILITY','synthetic','2026-12-02 00:00:00')"
            )).lastrowid
        self.addCleanup(self.clear_feedback_photo, feedback)
        image = BytesIO()
        Image.new("RGB", (2, 2), "green").save(image, format="PNG")
        image.seek(0)
        uploaded = owner.post(url, headers=headers,
                              data={"context": "public_feedback", "file": (image, "../../client-name.png")})
        self.assertEqual(uploaded.status_code, 201, uploaded.get_json())
        identifier = uploaded.get_json()["attachmentId"]
        self.addCleanup((directory / identifier).unlink, missing_ok=True)
        download_url = f"{url}/{identifier}"
        self.assertEqual(owner.get(download_url).status_code, 404)
        with self.app.app_context(), self.engine.connect() as c, c.begin() as transaction:
            with self.assertRaises(NotFound):
                claim_attachment(c, identifier=identifier, context="public_feedback", record_id=feedback,
                                 user=other.get("/api/v1/me").get_json())
            claim_attachment(c, identifier=identifier, context="public_feedback", record_id=feedback, user=identity)
            transaction.rollback()
        self.assertEqual(owner.get(download_url).status_code, 404)
        with self.app.app_context(), self.engine.begin() as c:
            claim_attachment(c, identifier=identifier, context="public_feedback", record_id=feedback, user=identity)
        with owner.get(download_url) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/png")
            self.assertEqual(Image.open(BytesIO(response.data)).size, (2, 2))
        self.assertEqual(other.get(download_url).status_code, 404)
        self.assertEqual(self.login("test_admin").get(download_url).status_code, 404)
        self.assertEqual(self.app.test_client().get(download_url).status_code, 401)
        self.assertEqual(owner.get(f"{url}/..%5canything").status_code, 404)

    def clear_feedback_photo(self, feedback):
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM attachment WHERE context_kind='public_feedback'"))
            c.execute(text("DELETE FROM public_feedback WHERE public_feedback_id=:id"), {"id": feedback})

    def test_invalid_photo_is_rejected_and_expired_staging_is_cleaned(self):
        owner = self.login("test_public_a")
        url = "/api/v1/attachments"
        headers = {"X-CSRF-Token": owner.get_cookie(CSRF_COOKIE).value}
        directory = Path(os.environ["GARDEN_TEST_ATTACHMENT_DIR"])
        before = set(directory.iterdir())
        self.assertEqual(owner.post(url, headers=headers, data={
            "context": "public_feedback", "file": (BytesIO(b"not an image"), "forged.png"),
        }).status_code, 422)
        self.assertEqual(set(directory.iterdir()), before)
        image = BytesIO()
        Image.new("RGB", (3, 3), "green").save(image, format="JPEG")
        image.seek(0)
        response = owner.post(url, headers=headers, data={"context": "public_feedback", "file": (image, "photo.jpg")})
        self.assertEqual(response.status_code, 201, response.get_json())
        identifier = response.get_json()["attachmentId"]
        self.addCleanup(self.clear_feedback_photo, 0)
        self.addCleanup((directory / identifier).unlink, missing_ok=True)
        self.assertTrue((directory / identifier).is_file())
        self.app.extensions["clock"] = lambda: datetime.now(UTC) + timedelta(days=2)
        result = self.app.test_cli_runner().invoke(args=["purge-staged-attachments"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(set(directory.iterdir()), before)
        with self.engine.connect() as c:
            self.assertIsNone(c.execute(
                text("SELECT 1 FROM attachment WHERE attachment_id=:id"), {"id": identifier}
            ).first())

    def test_shared_dictionaries_support_scoped_creation_edit_and_read(self):
        admin = self.login("test_admin")
        reader = self.login("test_pest_a")
        public = self.login("test_public_a")
        root = "/api/v1"
        headers = {"X-CSRF-Token": admin.get_cookie(CSRF_COOKIE).value}
        samples = (
            ("maintenance-units", "maintenance_unit", "unitName", {}),
            ("maintenance-teams", "maintenance_team", "teamName", {}),
            ("plant-species", "plant_species", "speciesName", {}),
            ("pest-species", "pest_species", "chineseName",
             {"occurrencePattern": "synthetic", "dangerGrade": "LIGHT", "latinName": None}),
            ("materials", "material", "materialName", {"stockUnit": "kg"}),
            ("pesticides", "pesticide", "pesticideName", {"stockUnit": "L"}),
        )
        identifiers = {}
        for kind, table, name, properties in samples:
            with self.subTest(kind=kind):
                path = f"{root}/admin/dictionaries/{kind}"
                created = admin.post(path, json={name: "synthetic", **properties}, headers=headers)
                self.assertEqual(created.status_code, 201, created.get_json())
                identifier = created.get_json()["id"]
                self.addCleanup(self.clear_dictionary, table, identifier)
                identifiers[kind] = identifier
                change_path = f"{path}/{identifier}"
                updated = admin.patch(change_path, json={name: "synthetic updated"}, headers=headers)
                self.assertEqual(updated.status_code, 200)
                index = f"{root}/dictionaries/{kind}"
                record, = [row for row in admin.get(index).get_json()["items"] if row["id"] == identifier]
                self.assertEqual(record, {"id": identifier, name: "synthetic updated", **properties})
                self.assertEqual(public.get(index).status_code, 403)
                self.assertEqual(admin.delete(change_path, headers=headers).status_code, 405)
        self.assertEqual(reader.get(f"{root}/dictionaries/pest-species").status_code, 200)
        self.assertEqual(reader.get(f"{root}/dictionaries/materials").status_code, 403)
        self.assertEqual(reader.post(f"{root}/admin/dictionaries/pesticides", json={}).status_code, 403)
        self.assertEqual(
            admin.patch(f"{root}/admin/dictionaries/materials/{identifiers['materials']}",
                        json={"stockUnit": "L"}, headers=headers).status_code, 422,
        )
        self.assertEqual(
            admin.post(f"{root}/admin/dictionaries/roles", json={"roleName": "第八个角色"}, headers=headers).status_code,
            404,
        )
        self.assertEqual(len(admin.get(f"{root}/dictionaries/roles").get_json()["items"]), 7)
        with self.engine.connect() as c, c.begin() as transaction:
            unit = identifiers["maintenance-units"]
            c.execute(text(
                "INSERT INTO green_space(name,space_type,area_m2,district_name,maintenance_grade,"
                "center_longitude,center_latitude,established_year,maintenance_unit_id) "
                "VALUES ('synthetic','PARK',1,'test','FIRST',116,40,2020,:unit)"
            ), {"unit": unit})
            with self.assertRaises(IntegrityError) as failure:
                c.execute(text("DELETE FROM maintenance_unit WHERE maintenance_unit_id=:id"), {"id": unit})
            self.assertEqual(failure.exception.orig.args[0], 1451)
            transaction.rollback()

    def clear_dictionary(self, table, identifier):
        with self.engine.begin() as c:
            c.execute(text(f"DELETE FROM {table} WHERE {table}_id=:id"), {"id": identifier})

    def test_inventory_roles_balance_and_movement_rollback(self):
        agency = self.login("test_institution")
        crew = self.login("test_team_a")
        pest = self.login("test_pest_a")
        admin = self.login("test_admin")
        base = "/api/v1/inventory"
        headers = {"X-CSRF-Token": agency.get_cookie(CSRF_COOKIE).value}
        with self.engine.begin() as c:
            material = c.execute(text(
                "INSERT INTO material(material_name,stock_unit) VALUES ('测试物料','kg')"
            )).lastrowid
            pesticide = c.execute(text(
                "INSERT INTO pesticide(pesticide_name,stock_unit) VALUES ('测试药剂','L')"
            )).lastrowid
        self.addCleanup(self.clear_inventory, material, pesticide)
        for kind, identifier in (("material", material), ("pesticide", pesticide)):
            data = {"itemType": kind, "itemId": str(identifier), "quantity": "10", "reason": "测试补货"}
            response = agency.post(f"{base}/replenishments", headers=headers, json=data)
            self.assertEqual(response.status_code, 201, response.get_json())
            self.assertEqual(response.json["stockQuantity"], "10.0000")
            balances = agency.get(f"{base}/balances", query_string={"itemType": kind}).json["items"]
            balance, = [item for item in balances if item["itemId"] == str(identifier)]
            self.assertEqual(balance["stockQuantity"], "10.0000")
            movement, = agency.get(f"{base}/movements", query_string={"itemType": kind,
                                    "itemId": str(identifier)}).json["items"]
            self.assertEqual(movement["quantityDelta"], "10.0000")
            self.assertEqual(movement["stockAfter"], balance["stockQuantity"])
            self.assertEqual(movement["movementId"], response.json["movementId"])
        for role, allowed, denied in ((crew, "material", "pesticide"), (pest, "pesticide", "material")):
            self.assertEqual(role.get(f"{base}/balances?itemType={allowed}").status_code, 200)
            self.assertEqual(role.get(f"{base}/balances?itemType={denied}").status_code, 403)
            self.assertEqual(role.get(f"{base}/movements").status_code, 403)
        self.assertEqual(admin.get(f"{base}/balances?itemType=material").status_code, 403)
        data = {"itemType": "material", "itemId": str(material), "quantity": "2", "reason": "回滚测试"}
        self.assertEqual(crew.post(f"{base}/replenishments", json=data).status_code, 403)
        with patch("garden_app.inventory.record_event", side_effect=RuntimeError):
            response = agency.post(f"{base}/replenishments", headers=headers, json=data)
            self.assertEqual(response.status_code, 500)
        with self.engine.connect() as c:
            self.assertEqual(str(c.execute(text("SELECT stock_quantity FROM material WHERE material_id=:id"),
                                           {"id": material}).scalar_one()), "10.0000")
            self.assertEqual(c.execute(text("SELECT COUNT(*) FROM inventory_movement")).scalar_one(), 2)
            self.assertEqual(c.execute(text("SELECT COUNT(*) FROM audit_event WHERE object_type='inventory'"))
                             .scalar_one(), 2)

    def clear_inventory(self, material, pesticide):
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM inventory_movement WHERE material_id=:material OR pesticide_id=:pesticide"),
                      {"material": material, "pesticide": pesticide})
            c.execute(text("DELETE FROM material WHERE material_id=:id"), {"id": material})
            c.execute(text("DELETE FROM pesticide WHERE pesticide_id=:id"), {"id": pesticide})
