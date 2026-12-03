"""MySQL acceptance of resource workflows against synthetic data."""

import os
import unittest
from datetime import UTC, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from PIL import Image

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from werkzeug.exceptions import Conflict, UnprocessableEntity

from garden_app import create_app
from garden_app.auth import CSRF_COOKIE
from garden_app.maintenance_plans import require_plan_for_order
from garden_app.inventory import change_stock
from garden_app.public_catalog import load_target
from garden_app.work_orders import lock_order
from tests.fixtures import FixtureClock, fixture_engine, seed_accounts


@unittest.skipUnless(os.getenv("GARDEN_TEST_MYSQL") == "1", "requires isolated MySQL runner")
class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.engine = fixture_engine()
        self.clock = FixtureClock(datetime(2026, 12, 3, 3, 0, tzinfo=UTC))
        self.app = create_app("acceptance", clock=self.clock)
        self.app.config["GARDEN_DISTRICT_NAME"] = "测试区"
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.clear_records)
        with self.engine.begin() as connection:
            self.password = seed_accounts(connection)
            self.unit = connection.execute(
                text("INSERT INTO maintenance_unit(unit_name) VALUES ('测试养护单位')")
            ).lastrowid

    def clear_records(self):
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE user_account SET maintenance_team_id=NULL WHERE maintenance_team_id IS NOT NULL"))
            for table in ("feedback_handling_log", "fulfillment_log", "fulfillment_reminder", "adoption_agreement",
                          "adoption_application", "adoption_target", "inventory_movement",
                          "pest_treatment", "attachment", "public_feedback", "pest_alert_evaluation",
                          "pest_alert_rule", "pest_monitoring", "pest_species", "pesticide",
                          "material_usage", "work_log", "material",
                          "work_order_plan", "work_order_notice", "work_order", "maintenance_plan", "maintenance_team",
                          "resource_ledger_snapshot", "green_space_change", "tree_rejuvenation",
                          "ancient_tree", "planting_configuration", "plant_species",
                          "facility_inspection", "irrigation_log", "irrigation_suggestion", "irrigation_facility",
                          "green_space", "maintenance_unit",
                          "audit_event", "auth_session", "user_role", "user_account"):
                suffix = {"work_order": " ORDER BY work_order_id DESC",
                          "inventory_movement": " ORDER BY inventory_movement_id DESC"}.get(table, "")
                connection.exec_driver_sql(f"DELETE FROM {table}{suffix}")
        app_engine = self.app.extensions.get("database_engine")
        if app_engine is not None:
            app_engine.dispose()

    def login(self, username):
        client = self.app.test_client()
        csrf = client.get("/api/v1/auth/csrf").json["csrfToken"]
        response = client.post("/api/v1/auth/login", headers={"X-CSRF-Token": csrf},
                               json={"username": username, "password": self.password})
        self.assertEqual(response.status_code, 200, response.get_json())
        return client, {"X-CSRF-Token": client.get_cookie(CSRF_COOKIE).value}

    def green_space(self):
        return {
            "name": "测试绿地", "districtName": "测试区", "spaceType": "PARK", "maintenanceGrade": "FIRST",
            "areaM2": "100.25", "centerLongitude": "116.100001", "centerLatitude": "40.100001",
            "establishedYear": 2020, "maintenanceUnitId": str(self.unit),
            "boundary": {"type": "Polygon", "coordinates": [
                [[116.1, 40.1], [116.2, 40.1], [116.2, 40.2], [116.1, 40.1]]
            ]},
        }

    def test_resource_can_create_and_institution_reads_only_its_district(self):
        resource, headers = self.login("test_resource")
        institution, institution_headers = self.login("test_institution")
        base = "/api/v1/green-spaces"
        body = self.green_space()
        result = resource.post(base, headers=headers, json=body)
        self.assertEqual(result.status_code, 201, result.get_json())
        identifier = result.json["greenSpaceId"]
        with self.engine.begin() as connection:
            outside = connection.execute(text(
                "INSERT INTO green_space(name,space_type,area_m2,district_name,maintenance_grade,"
                "center_longitude,center_latitude,established_year,maintenance_unit_id) "
                "VALUES ('区外资料','PARK',1,'其他区','FIRST',116,40,2020,:unit)"
            ), {"unit": self.unit}).lastrowid
            self.assertEqual(connection.execute(text(
                "SELECT object_key FROM audit_event WHERE action_type='CREATE' AND object_type='green_space'"
            )).scalar_one(), identifier)

        self.assertEqual(institution.get(f"{base}/{identifier}").json, body | {
            "greenSpaceId": identifier, "maintenanceUnitName": "测试养护单位",
        })
        self.assertEqual(institution.get(f"{base}/{outside}").status_code, 404)
        self.assertEqual(institution.get(base, query_string={"districtName": "其他区"}).json["items"], [])
        self.assertEqual([item["greenSpaceId"] for item in institution.get(base).json["items"]], [identifier])
        self.assertEqual(institution.post(base, headers=institution_headers, json=body).status_code, 403)
        self.assertEqual(self.login("test_public_a")[0].get(base).status_code, 403)
        self.assertNotIn("新建绿地档案", institution.get("/green-spaces").get_data(as_text=True))
        self.assertIn("测试养护单位", institution.get(f"/green-spaces/{identifier}").get_data(as_text=True))
        self.assertEqual(institution.get("/green-spaces/new").status_code, 403)
        self.app.config["GARDEN_DISTRICT_NAME"] = ""
        self.assertEqual(institution.get(base).status_code, 503)

    def test_create_validates_input_and_supports_html(self):
        import json

        resource, headers = self.login("test_resource")
        base = "/api/v1/green-spaces"
        body = self.green_space()
        invalid = (
            {"areaM2": "-1"}, {"maintenanceUnitId": str(self.unit + 9999)},
            {"centerLatitude": "90.001"}, {"districtName": "其他区"},
            {"boundary": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 0], [1, 1]]]}},
        )
        for change in invalid:
            with self.subTest(change=change):
                self.assertEqual(resource.post(base, headers=headers, json=body | change).status_code, 422)
        self.assertEqual(resource.post(base, json=body).status_code, 403)
        self.assertIn("测试养护单位", resource.get("/green-spaces/new").get_data(as_text=True))
        form = body | {"boundary": json.dumps(body["boundary"]), "csrf_token": headers["X-CSRF-Token"]}
        result = resource.post("/green-spaces", data=form, follow_redirects=True)
        self.assertEqual(result.status_code, 200)
        self.assertIn("测试绿地", result.get_data(as_text=True))

    def test_plant_configuration_reuses_combination_and_validates_references(self):
        resource, headers = self.login("test_resource")
        base = "/api/v1/green-spaces"
        green = resource.post(base, headers=headers, json=self.green_space()).json["greenSpaceId"]
        with self.engine.begin() as connection:
            species = connection.execute(text("INSERT INTO plant_species(species_name) VALUES ('测试植物')")).lastrowid
        index = f"{base}/{green}/plant-configurations"
        path = f"{index}/{species}"
        data = {"plantedQuantity": 8, "plantedAreaM2": "4.25", "plantedAt": "2025-01-01T08:00:00+08:00",
                "growthStatus": "SEEDLING"}
        first = resource.put(path, headers=headers, json=data)
        self.assertEqual(first.status_code, 200, first.get_json())
        second = resource.put(path, headers=headers, json=data | {"plantedQuantity": 10, "growthStatus": "MATURE"})
        self.assertEqual(second.status_code, 200, second.get_json())
        self.assertEqual(first.json, second.json)
        item, = resource.get(index).json["items"]
        self.assertEqual(item["plantedQuantity"], 10)
        self.assertEqual(item["growthStatus"], "MATURE")
        self.assertEqual(item["plantedAt"], "2025-01-01T00:00:00+00:00")
        self.assertEqual(resource.put(f"{index}/{species + 1000}", headers=headers, json=data).status_code, 422)
        self.assertEqual(resource.put(path, headers=headers, json=data | {"plantedAreaM2": "-1"}).status_code, 422)
        institution, institution_headers = self.login("test_institution")
        self.assertEqual(institution.put(path, headers=institution_headers, json=data).status_code, 403)

    def test_independent_ancient_tree_and_optional_green_space_link(self):
        resource, headers = self.login("test_resource")
        green = resource.post("/api/v1/green-spaces", headers=headers, json=self.green_space()).json["greenSpaceId"]
        url = "/api/v1/ancient-trees"
        body = {"speciesName": "测试古树", "treeAgeYears": 200, "protectionGrade": "SECOND", "growthStatus": "GOOD",
                "locationDescription": "测试路北侧", "ownershipUnitName": "测试单位", "recognizedDate": "2020-02-29"}
        no_location = {key: value for key, value in body.items() if key != "locationDescription"}
        self.assertEqual(resource.post(url, headers=headers, json=no_location).status_code, 422)
        independent = resource.post(url, headers=headers, json=body)
        self.assertEqual(independent.status_code, 201, independent.get_json())
        identifier = independent.json["ancientTreeId"]
        self.assertIsNone(resource.get(f"{url}/{identifier}").json["greenSpaceId"])
        self.assertEqual(resource.patch(f"{url}/{identifier}", headers=headers,
                                        json={"greenSpaceId": "999999999"}).status_code, 422)
        related = resource.patch(f"{url}/{identifier}", headers=headers, json={"greenSpaceId": green})
        self.assertEqual(related.status_code, 200, related.get_json())
        self.assertEqual(resource.get(url, query_string={"greenSpaceId": green}).json["items"][0]["greenSpaceId"], green)
        self.assertEqual(resource.patch(f"{url}/{identifier}", headers=headers,
                                        json={"greenSpaceId": None}).status_code, 200)
        self.assertIsNone(resource.get(f"{url}/{identifier}").json["greenSpaceId"])
        self.assertEqual(self.login("test_institution")[0].get(url).status_code, 403)

    def test_green_space_changes_are_reviewed_atomically_and_stale_edits_are_rejected(self):
        resource, headers = self.login("test_resource")
        index = "/api/v1/green-spaces"
        green = resource.post(index, headers=headers, json=self.green_space()).json["greenSpaceId"]
        path = f"{index}/{green}"
        first = resource.patch(path, headers=headers, json={"areaM2": "125"})
        self.assertEqual(first.status_code, 201, first.get_json())
        second = resource.patch(path, headers=headers, json={"maintenanceGrade": "SECOND"})
        self.assertEqual(second.status_code, 201, second.get_json())
        review = "/api/v1/green-space-changes"
        first_review = f"{review}/{first.json['greenSpaceChangeId']}/review"
        second_review = f"{review}/{second.json['greenSpaceChangeId']}/review"
        self.assertEqual(resource.get(path).json["areaM2"], "100.25")
        institution, institution_headers = self.login("test_institution")
        self.assertEqual(institution.post(first_review, headers=institution_headers,
                                          json={"reviewStatus": "APPROVED"}).status_code, 403)
        approved = resource.post(first_review, headers=headers, json={"reviewStatus": "APPROVED"})
        self.assertEqual(approved.status_code, 200, approved.get_json())
        self.assertEqual(resource.get(path).json["areaM2"], "125.00")
        self.assertEqual(resource.post(first_review, headers=headers, json={"reviewStatus": "APPROVED"}).status_code, 409)
        self.assertEqual(resource.post(second_review, headers=headers, json={"reviewStatus": "APPROVED"}).status_code, 409)
        self.assertEqual(resource.post(second_review, headers=headers, json={"reviewStatus": "REJECTED"}).status_code, 200)
        self.assertEqual(resource.get(path).json["maintenanceGrade"], "FIRST")
        history = resource.get(f"{path}/changes").json["items"]
        self.assertEqual([item["reviewStatus"] for item in history], ["REJECTED", "APPROVED"])
        self.assertEqual(history[1]["previousValues"], {"areaM2": "100.25"})
        self.assertEqual(history[1]["proposedValues"], {"areaM2": "125.00"})
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM audit_event WHERE action_type='REVIEW_CHANGE'"
            )).scalar_one(), 2)

    def test_rejuvenation_counts_only_approved_implementation_and_preserves_review_history(self):
        resource, headers = self.login("test_resource")
        body = {"speciesName": "测试古树", "treeAgeYears": 200, "protectionGrade": "SECOND", "growthStatus": "WEAK",
                "locationDescription": "测试路北侧", "ownershipUnitName": "测试单位", "recognizedDate": "2020-02-29"}
        base = "/api/v1/ancient-trees"
        identifier = resource.post(base, headers=headers, json=body).json["ancientTreeId"]
        tree = f"{base}/{identifier}"
        data = {"treatmentPlan": "测试方案", "implementationDetails": "测试实施内容",
                "implementedAt": "2025-05-01T12:00:00+08:00"}
        index = f"{tree}/rejuvenations"
        ids = []
        for _ in range(3):
            response = resource.post(index, headers=headers, json=data)
            self.assertEqual(response.status_code, 201, response.get_json())
            ids.append(response.json["rejuvenationId"])
        self.assertEqual(resource.get(tree).json["rejuvenationCount"], 0)
        first = f"/api/v1/rejuvenations/{ids[0]}/review"
        second = f"/api/v1/rejuvenations/{ids[1]}/review"
        institution, other_headers = self.login("test_institution")
        approval = {"reviewStatus": "APPROVED", "growthStatus": "FAIR"}
        self.assertEqual(institution.post(first, headers=other_headers, json=approval).status_code, 403)
        self.assertEqual(resource.post(first, headers=headers, json=approval).status_code, 200)
        self.assertEqual(resource.post(first, headers=headers, json=approval).status_code, 409)
        self.assertEqual(resource.post(second, headers=headers, json={"reviewStatus": "REJECTED"}).status_code, 200)
        tree_record = resource.get(tree).json
        self.assertEqual(tree_record["rejuvenationCount"], 1)
        self.assertEqual(tree_record["growthStatus"], "FAIR")
        self.assertEqual([item["reviewStatus"] for item in resource.get(index).json["items"]],
                         ["PENDING", "REJECTED", "APPROVED"])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM audit_event WHERE object_type='tree_rejuvenation' AND action_type='REVIEW'"
            )).scalar_one(), 2)

    def test_resource_ledger_snapshot_stays_fixed_after_approved_change(self):
        resource, headers = self.login("test_resource")
        greens = "/api/v1/green-spaces"
        green = resource.post(greens, headers=headers, json=self.green_space() | {
            "maintenanceGrade": "SECOND",
        }).json["greenSpaceId"]
        with self.engine.begin() as connection:
            for name in ("测试树种一", "测试树种二"):
                plant = connection.execute(text("INSERT INTO plant_species (species_name) VALUES (:name)"),
                                           {"name": name}).lastrowid
                connection.execute(text(
                    "INSERT INTO planting_configuration(green_space_id,plant_species_id,planted_quantity,"
                    "planted_area_m2,planted_at,growth_status,updated_at) "
                    "VALUES (:green,:plant,2,12,'2026-01-01','MATURE','2026-01-01')"
                ), {"green": green, "plant": plant})
            connection.execute(text(
                "INSERT INTO ancient_tree(species_name,tree_age_years,protection_grade,growth_status,"
                "green_space_id,location_description,ownership_unit_name,recognized_date) "
                "VALUES ('测试树种',200,'SECOND','GOOD',:green,'测试位置','测试单位','2026-01-01'),"
                "('独立测试古树',300,'FIRST','FAIR',NULL,'测试道路','测试单位','2026-01-01')"
            ), {"green": green})
        index = "/api/v1/reports/resource-ledger"
        draft = resource.get(index).json
        self.assertEqual(draft["greenSpaceAreaM2"], "100.25")
        self.assertEqual(draft["ancientTreeCount"], 2)
        self.assertEqual(draft["unassignedAncientTreeCount"], 1)
        self.assertEqual(draft["byMaintenanceGrade"][2]["areaM2"], "100.25")
        self.assertEqual(resource.get(index, query_string={"year": 2025}).status_code, 404)
        self.assertEqual(resource.get("/reports/resource-ledger").status_code, 200)
        publication = resource.post(f"{index}/snapshots", headers=headers, json={"year": 2026})
        self.assertEqual(publication.status_code, 201, publication.get_json())
        self.assertEqual(resource.post(f"{index}/snapshots", headers=headers, json={"year": 2026}).status_code, 409)

        update = resource.patch(f"{greens}/{green}", headers=headers, json={"maintenanceGrade": "FIRST"})
        self.assertEqual(update.status_code, 201, update.get_json())
        review = f"/api/v1/green-space-changes/{update.json['greenSpaceChangeId']}/review"
        self.assertEqual(resource.post(review, headers=headers, json={"reviewStatus": "APPROVED"}).status_code, 200)
        self.assertEqual(resource.get(index).json["byMaintenanceGrade"][1]["areaM2"], "100.25")
        published = resource.get(index, query_string={"view": "published"}).json
        self.assertEqual(published["byMaintenanceGrade"][2]["areaM2"], "100.25")
        self.assertEqual(published["snapshotId"], publication.json["snapshotId"])
        self.clock.current = datetime(2026, 12, 31, 16, 0, tzinfo=UTC)
        resource, _ = self.login("test_resource")
        self.assertEqual(resource.get(index).json["year"], 2027)
        self.assertEqual(resource.get(index, query_string={"year": 2026}).json, published)
        self.assertEqual(self.login("test_institution")[0].get(index).status_code, 403)

    def test_maintenance_plan_review_controls_availability_for_new_orders(self):
        resource, green_headers = self.login("test_resource")
        institution, headers = self.login("test_institution")
        green = resource.post("/api/v1/green-spaces", headers=green_headers, json=self.green_space()).json["greenSpaceId"]
        with self.engine.begin() as connection:
            team = connection.execute(text("INSERT INTO maintenance_team(team_name) VALUES ('测试班组')")).lastrowid
        base = "/api/v1/maintenance-plans"
        data = {"greenSpaceId": green, "maintenanceTeamId": str(team), "workType": "PRUNE",
                "cycleType": "MONTH", "plannedHours": "12.75"}
        created = institution.post(base, headers=headers, json=data)
        self.assertEqual(created.status_code, 201, created.get_json())
        plan = created.json["maintenancePlanId"]
        self.assertFalse(created.json["isActive"])
        with self.engine.begin() as connection:
            with self.assertRaises(Conflict):
                require_plan_for_order(connection, int(plan), int(green))
        approve = f"{base}/{plan}/review"
        self.assertEqual(resource.post(approve, headers=green_headers, json={"reviewStatus": "APPROVED"}).status_code, 403)
        response = institution.post(approve, headers=headers, json={"reviewStatus": "APPROVED"})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(institution.post(approve, headers=headers, json={"reviewStatus": "REJECTED"}).status_code, 409)
        with self.engine.begin() as connection:
            require_plan_for_order(connection, int(plan), int(green))
            with self.assertRaises(UnprocessableEntity):
                require_plan_for_order(connection, int(plan), int(green) + 1000)
        rejected = institution.post(base, headers=headers, json=data).json["maintenancePlanId"]
        self.assertEqual(institution.post(f"{base}/{rejected}/review", headers=headers,
                                          json={"reviewStatus": "REJECTED"}).status_code, 200)
        plan_data, = institution.get(base, query_string={"reviewStatus": "REJECTED"}).json["items"]
        self.assertFalse(plan_data["isActive"])
        self.assertIsNotNone(plan_data["reviewedBy"])
        self.assertIsNotNone(plan_data["reviewedAt"])
        with self.engine.begin() as connection:
            with self.assertRaises(Conflict):
                require_plan_for_order(connection, int(rejected), int(green))

    def test_order_can_be_temporary_or_plan_linked_and_only_assigned_team_accepts(self):
        resource, green_headers = self.login("test_resource")
        institution, headers = self.login("test_institution")
        green_url = "/api/v1/green-spaces"
        green = resource.post(green_url, headers=green_headers, json=self.green_space()).json["greenSpaceId"]
        another = resource.post(green_url, headers=green_headers,
                                json=self.green_space() | {"name": "另一块绿地"}).json["greenSpaceId"]
        with self.engine.begin() as connection:
            for account in ("test_team_a", "test_team_b"):
                team = connection.execute(text("INSERT INTO maintenance_team(team_name) VALUES (:name)"),
                                          {"name": account}).lastrowid
                connection.execute(text("UPDATE user_account SET maintenance_team_id=:team WHERE username=:name"),
                                   {"team": team, "name": account})
                if account == "test_team_a":
                    assigned = team
        crew_a, crew_headers = self.login("test_team_a")
        crew_b, other_headers = self.login("test_team_b")
        plan_url = "/api/v1/maintenance-plans"
        plan = institution.post(plan_url, headers=headers, json={
            "greenSpaceId": green, "maintenanceTeamId": str(assigned), "workType": "PRUNE",
            "cycleType": "MONTH", "plannedHours": "12.75",
        }).json["maintenancePlanId"]
        base = "/api/v1/work-orders"
        data = {"greenSpaceId": green, "maintenanceTeamId": str(assigned), "workType": "PRUNE",
                "dueAt": "2026-12-10T12:00:00+08:00"}
        self.assertEqual(institution.post(base, headers=headers, json=data | {"maintenancePlanId": plan}).status_code, 409)
        self.assertEqual(institution.post(f"{plan_url}/{plan}/review", headers=headers,
                                          json={"reviewStatus": "APPROVED"}).status_code, 200)
        self.assertEqual(institution.post(base, headers=headers, json=data | {
            "maintenancePlanId": plan, "greenSpaceId": another,
        }).status_code, 422)
        response = institution.post(base, headers=headers, json=data | {"maintenancePlanId": plan})
        self.assertEqual(response.status_code, 201, response.get_json())
        order = response.json["workOrderId"]
        path = f"{base}/{order}"
        temporary = institution.post(base, headers=headers, json=data)
        self.assertEqual(temporary.status_code, 201, temporary.get_json())
        self.assertIsNone(institution.get(f"{base}/{temporary.json['workOrderId']}").json["maintenancePlanId"])
        self.assertEqual(institution.get(path).json["maintenancePlanId"], plan)
        self.assertEqual(crew_a.post(f"{path}/accept-assignment", headers=crew_headers).status_code, 409)
        self.assertEqual(institution.post(f"{path}/dispatch", headers=headers).status_code, 200)
        self.assertEqual(crew_b.get(path).status_code, 404)
        self.assertEqual(crew_b.get(base).json["items"], [])
        self.assertEqual(crew_b.post(f"{path}/accept-assignment", headers=other_headers).status_code, 404)
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(crew_a.post(f"{path}/accept-assignment", headers=crew_headers).json["orderStatus"], "IN_PROGRESS")
        original = crew_a.get(path).json
        self.assertLess(original["dispatchedAt"], original["assignmentAcceptedAt"])
        self.clock.advance(timedelta(minutes=1))
        self.assertEqual(crew_a.post(f"{path}/accept-assignment", headers=crew_headers).status_code, 409)
        self.assertEqual(crew_a.get(path).json, original)

    def active_orders(self, count):
        resource, green_headers = self.login("test_resource")
        green = resource.post("/api/v1/green-spaces", headers=green_headers, json=self.green_space()).json["greenSpaceId"]
        with self.engine.begin() as connection:
            team = connection.execute(text("INSERT INTO maintenance_team(team_name) VALUES ('测试班组')")).lastrowid
            connection.execute(text(
                "UPDATE user_account SET maintenance_team_id=:team WHERE username='test_team_a'"
            ), {"team": team})
        agency, agency_headers = self.login("test_institution")
        crew, headers = self.login("test_team_a")
        base = "/api/v1/work-orders"
        paths = []
        for _ in range(count):
            result = agency.post(base, headers=agency_headers, json={
                "greenSpaceId": green, "maintenanceTeamId": str(team), "workType": "PRUNE",
                "dueAt": "2026-12-10T12:00:00+08:00",
            })
            self.assertEqual(result.status_code, 201, result.get_json())
            path = f"{base}/{result.json['workOrderId']}"
            self.assertEqual(agency.post(f"{path}/dispatch", headers=agency_headers).status_code, 200)
            self.assertEqual(crew.post(f"{path}/accept-assignment", headers=headers).status_code, 200)
            paths.append(path)
        self.clock.advance(timedelta(minutes=10))
        return agency, agency_headers, crew, headers, paths

    def upload_order_photo(self, crew, headers, path):
        image = BytesIO()
        Image.new("RGB", (4, 4), "green").save(image, format="PNG")
        image.seek(0)
        result = crew.post("/api/v1/attachments", headers=headers, data={
            "context": "work_log", "workOrderId": path.rsplit("/", 1)[-1], "file": (image, "site.png"),
        })
        self.assertEqual(result.status_code, 201, result.get_json())
        attachment = result.json["attachmentId"]
        self.addCleanup((Path(os.environ["GARDEN_TEST_ATTACHMENT_DIR"]) / attachment).unlink, missing_ok=True)
        return attachment

    def test_work_log_atomic_material_consumption_and_photo_binding(self):
        agency, agency_headers, crew, headers, paths = self.active_orders(2)
        with self.engine.begin() as connection:
            team = connection.execute(text(
                "SELECT maintenance_team_id FROM user_account WHERE username='test_team_a'"
            )).scalar_one()
            connection.execute(text(
                "UPDATE user_account SET maintenance_team_id=:team WHERE username='test_team_b'"
            ), {"team": team})
            items = [connection.execute(text(
                "INSERT INTO material(material_name,stock_unit) VALUES (:name,'kg')"
            ), {"name": name}).lastrowid for name in ("测试物料甲", "测试物料乙")]
        another_crew_client, another_headers = self.login("test_team_b")
        for item in items:
            self.assertEqual(agency.post("/api/v1/inventory/replenishments", headers=agency_headers, json={
                "itemType": "material", "itemId": str(item), "quantity": "10", "reason": "测试补货",
            }).status_code, 201)
        line = {"materialId": str(items[0]), "quantity": "7", "unitPrice": "1.25"}
        data = {"startedAt": "2026-12-03T03:00:00Z", "endedAt": "2026-12-03T03:05:00Z",
                "workDescription": "测试作业", "laborHours": "0.10", "materials": [line]}
        first = f"{paths[0]}/work-logs"
        second = f"{paths[1]}/work-logs"
        bad_line = line | {"materialId": str(items[1]), "quantity": "11"}
        self.assertEqual(crew.post(first, headers=headers, json=data | {"materials": [line, bad_line]}).status_code, 409)
        self.assertEqual(crew.get(first).json["items"], [])
        barrier = Barrier(2)

        def concurrent_stock(connection, **values):
            barrier.wait(timeout=10)
            return change_stock(connection, **values)

        with patch("garden_app.work_logs.change_stock", side_effect=concurrent_stock), ThreadPoolExecutor(max_workers=2) as pool:
            left = pool.submit(crew.post, first, headers=headers, json=data)
            right = pool.submit(another_crew_client.post, second, headers=another_headers, json=data)
            responses = [left.result(timeout=20), right.result(timeout=20)]
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        winner = next(i for i, response in enumerate(responses) if response.status_code == 201)
        photo_client, photo_headers = ((another_crew_client, another_headers), (crew, headers))[winner]
        log = responses[winner].json["workLogId"]
        endpoint = f"{paths[winner]}/work-logs"
        records = crew.get(endpoint).json["items"]
        self.assertIsNone(records[0]["attachmentId"])
        self.assertEqual(records[0]["materials"][0]["quantity"], "7.0000")
        self.assertEqual(crew.get(f"{paths[1 - winner]}/work-logs").json["items"], [])
        photo = self.upload_order_photo(photo_client, photo_headers, paths[winner])
        self.assertEqual(crew.get(f"/api/v1/attachments/{photo}").status_code, 404)
        self.assertEqual(photo_client.post(f"{endpoint}/{log}/photo", headers=photo_headers,
                                           json={"attachmentId": photo}).status_code, 200)
        with crew.get(f"/api/v1/attachments/{photo}") as response:
            self.assertEqual(response.status_code, 200)
        self.assertEqual(agency.get(endpoint).json["items"][0]["attachmentId"], photo)
        with self.engine.connect() as connection:
            self.assertEqual([str(value) for value in connection.execute(text(
                "SELECT stock_quantity FROM material ORDER BY material_id"
            )).scalars()], ["3.0000", "10.0000"])
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM inventory_movement m JOIN material_usage u USING (material_usage_id) "
                "WHERE m.movement_type='CONSUMPTION' AND m.quantity_delta=-u.issued_quantity"
            )).scalar_one(), 1)

    def test_order_completion_and_submission_require_separate_steps_and_bound_photo(self):
        _, _, crew, headers, (order, other_order) = self.active_orders(2)
        complete = f"{order}/complete"
        submit = f"{order}/submit-for-inspection"
        self.assertEqual(crew.post(complete, headers=headers).status_code, 409)
        body = {"startedAt": "2026-12-03T03:00:00Z", "endedAt": "2026-12-03T03:05:00Z",
                "workDescription": "测试作业", "laborHours": "0.10", "materials": []}
        first = crew.post(f"{order}/work-logs", headers=headers, json=body)
        second = crew.post(f"{order}/work-logs", headers=headers, json=body)
        self.assertEqual([first.status_code, second.status_code], [201, 201])
        first_photo = f"{order}/work-logs/{first.json['workLogId']}/photo"
        second_photo = f"{order}/work-logs/{second.json['workLogId']}/photo"
        self.assertEqual(crew.post(submit, headers=headers).status_code, 409)
        completed = crew.post(complete, headers=headers)
        self.assertEqual(completed.status_code, 200, completed.get_json())
        self.assertIsNone(crew.get(order).json["inspectionSubmittedAt"])
        with self.engine.begin() as connection:
            connection.execute(text(
                "UPDATE work_log SET photo_path='archive/legacy.jpg' WHERE work_log_id=:id"
            ), {"id": first.json["workLogId"]})
        foreign_photo = self.upload_order_photo(crew, headers, other_order)
        self.assertEqual(crew.post(first_photo, headers=headers, json={"attachmentId": foreign_photo}).status_code, 404)
        photo = self.upload_order_photo(crew, headers, order)
        missing = crew.post(submit, headers=headers)
        self.assertEqual(missing.status_code, 409)
        self.assertEqual(missing.json["code"], "SITE_PHOTO_REQUIRED")
        self.assertEqual(crew.post(first_photo, headers=headers, json={"attachmentId": photo}).status_code, 200)
        self.clock.advance(timedelta(minutes=1))
        submitted = crew.post(submit, headers=headers)
        self.assertEqual(submitted.status_code, 200, submitted.get_json())
        self.assertLess(completed.json["completedAt"], submitted.json["inspectionSubmittedAt"])
        self.assertEqual(crew.post(second_photo, headers=headers, json={"attachmentId": photo}).status_code, 409)
        self.assertEqual(crew.post(complete, headers=headers).status_code, 409)
        self.assertEqual(crew.post(submit, headers=headers).status_code, 409)
        self.assertEqual(crew.get(order).json["inspectionSubmittedAt"], submitted.json["inspectionSubmittedAt"])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT photo_path FROM work_log WHERE work_log_id=:id"),
                                                {"id": first.json["workLogId"]}).scalar_one(), "archive/legacy.jpg")

    def submit_order(self, crew, headers, order):
        photo = self.upload_order_photo(crew, headers, order)
        start = (self.clock.current - timedelta(minutes=10)).isoformat()
        body = {"startedAt": start, "endedAt": self.clock.current.isoformat(), "workDescription": "测试作业",
                "laborHours": "0.10", "materials": [], "attachmentId": photo}
        created = crew.post(f"{order}/work-logs", headers=headers, json=body)
        self.assertEqual(created.status_code, 201, created.get_json())
        self.assertEqual(crew.post(f"{order}/complete", headers=headers).status_code, 200)
        self.assertEqual(crew.post(f"{order}/submit-for-inspection", headers=headers).status_code, 200)

    def test_only_institution_inspects_submitted_orders_once_and_failure_is_retained(self):
        agency, agency_headers, crew, headers, (first, second) = self.active_orders(2)
        acceptance = {"acceptanceResult": "PASS"}
        self.assertEqual(agency.post(f"{first}/inspection", headers=agency_headers, json=acceptance).status_code, 409)
        self.submit_order(crew, headers, first)
        self.submit_order(crew, headers, second)
        self.assertEqual(crew.post(f"{first}/inspection", headers=headers, json=acceptance).status_code, 403)
        another_agency, another_headers = self.login("test_institution")
        barrier = Barrier(2)

        def simultaneous_lock(*args, **kwargs):
            barrier.wait(timeout=10)
            return lock_order(*args, **kwargs)

        with patch("garden_app.work_orders.lock_order", side_effect=simultaneous_lock), ThreadPoolExecutor(2) as pool:
            requests = [
                pool.submit(client.post, f"{first}/inspection", headers=token, json=acceptance)
                for client, token in ((agency, agency_headers), (another_agency, another_headers))
            ]
            self.assertEqual(sorted(result.result(timeout=20).status_code for result in requests), [200, 409])
        accepted = agency.get(first).json
        self.assertEqual((accepted["orderStatus"], accepted["acceptanceResult"]), ("ACCEPTED", "PASS"))
        self.assertGreaterEqual(accepted["acceptanceAt"], accepted["inspectionSubmittedAt"])
        fail = {"acceptanceResult": "FAIL"}
        self.assertEqual(agency.post(f"{first}/inspection", headers=agency_headers, json=fail).status_code, 409)
        self.assertEqual(agency.post(f"{second}/inspection", headers=agency_headers, json=fail).status_code, 200)
        failed = agency.get(second).json
        self.assertEqual((failed["orderStatus"], failed["acceptanceResult"]), ("COMPLETED", "FAIL"))
        self.assertIsNotNone(failed["acceptorUserAccountId"])
        self.assertEqual(agency.post(f"{second}/inspection", headers=agency_headers, json=acceptance).status_code, 409)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM audit_event WHERE object_type='work_order' AND action_type='INSPECT'"
            )).scalar_one(), 2)

    def test_rework_retains_failed_parent_and_only_one_active_child(self):
        agency, agency_headers, crew, headers, (original,) = self.active_orders(1)
        data = {"dueAt": "2026-12-10T12:00:00+08:00"}
        fail = {"acceptanceResult": "FAIL"}
        self.assertEqual(agency.post(f"{original}/reworks", headers=agency_headers, json=data).status_code, 409)
        self.submit_order(crew, headers, original)
        self.assertEqual(agency.post(f"{original}/inspection", headers=agency_headers, json=fail).status_code, 200)
        snapshot = agency.get(original).json
        another, second_headers = self.login("test_institution")
        barrier = Barrier(2)

        def simultaneous_lock(*args, **kwargs):
            barrier.wait(timeout=10)
            return lock_order(*args, **kwargs)

        with patch("garden_app.work_orders.lock_order", side_effect=simultaneous_lock), ThreadPoolExecutor(2) as pool:
            requests = [
                pool.submit(client.post, f"{original}/reworks", headers=token, json=data)
                for client, token in ((agency, agency_headers), (another, second_headers))
            ]
            attempts = [request.result(timeout=20) for request in requests]
        self.assertEqual(sorted(response.status_code for response in attempts), [201, 409])
        child = next(response.json["workOrderId"] for response in attempts if response.status_code == 201)
        expected_parent = snapshot["workOrderId"]
        for round_no in range(3):
            path = f"/api/v1/work-orders/{child}"
            self.assertEqual(agency.get(path).json["parentWorkOrderId"], expected_parent)
            if round_no == 2:
                break
            self.assertEqual(agency.post(f"{path}/dispatch", headers=agency_headers).status_code, 200)
            self.assertEqual(crew.post(f"{path}/accept-assignment", headers=headers).status_code, 200)
            self.clock.advance(timedelta(minutes=10))
            self.submit_order(crew, headers, path)
            self.assertEqual(agency.post(f"{path}/inspection", headers=agency_headers, json=fail).status_code, 200)
            successor = agency.post(f"{path}/reworks", headers=agency_headers, json=data)
            self.assertEqual(successor.status_code, 201, successor.get_json())
            expected_parent, child = child, successor.json["workOrderId"]
        self.assertEqual(agency.get(original).json, snapshot)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM work_order WHERE parent_work_order_id IS NOT NULL"
            )).scalar_one(), 3)

    def test_only_institution_voids_unstarted_orders_without_work_logs(self):
        agency, agency_headers, crew, headers, (started,) = self.active_orders(1)
        record = agency.get(started).json
        base = "/api/v1/work-orders"
        data = {key: record[key] for key in ("greenSpaceId", "maintenanceTeamId", "workType", "dueAt")}
        orders = []
        for _ in range(3):
            response = agency.post(base, headers=agency_headers, json=data)
            self.assertEqual(response.status_code, 201, response.get_json())
            orders.append(response.json["workOrderId"])
        pending, dispatched, with_log = [f"{base}/{order}" for order in orders]
        self.assertEqual(agency.post(f"{dispatched}/dispatch", headers=agency_headers).status_code, 200)
        self.assertEqual(agency.post(f"{with_log}/dispatch", headers=agency_headers).status_code, 200)
        with self.engine.begin() as connection:
            worker = connection.execute(text(
                "SELECT user_account_id FROM user_account WHERE username='test_team_a'"
            )).scalar_one()
            connection.execute(text(
                "INSERT INTO work_log(work_order_id,worker_user_account_id,started_at,ended_at,work_description,labor_hours) "
                "VALUES (:id,:worker,'2026-12-03 03:00:00','2026-12-03 03:01:00','历史作业测试',0)"
            ), {"id": orders[2], "worker": worker})
        self.assertEqual(crew.post(f"{pending}/void", headers=headers).status_code, 403)
        self.assertEqual(agency.post(f"{started}/void", headers=agency_headers).status_code, 409)
        self.assertEqual(agency.post(f"{with_log}/void", headers=agency_headers).status_code, 409)
        self.submit_order(crew, headers, started)
        self.assertEqual(agency.post(f"{started}/inspection", headers=agency_headers,
                                     json={"acceptanceResult": "PASS"}).status_code, 200)
        self.assertEqual(agency.post(f"{started}/void", headers=agency_headers).status_code, 409)
        for order in (pending, dispatched):
            self.assertEqual(agency.post(f"{order}/void", headers=agency_headers).json["orderStatus"], "VOID")
            self.assertEqual(agency.get(order).json["orderStatus"], "VOID")
            self.assertEqual(agency.post(f"{order}/void", headers=agency_headers).status_code, 409)

    def test_team_performance_uses_period_end_and_separate_rework_and_labor_samples(self):
        agency, _, crew, _, (path,) = self.active_orders(1)
        order = agency.get(path).json
        with self.engine.begin() as connection:
            actor = connection.execute(text(
                "SELECT user_account_id FROM user_account WHERE username='test_institution'"
            )).scalar_one()
            worker = connection.execute(text(
                "SELECT user_account_id FROM user_account WHERE username='test_team_a'"
            )).scalar_one()
            other = connection.execute(text("INSERT INTO maintenance_team(team_name) VALUES ('另一班组')")).lastrowid
            insert = text(
                "INSERT INTO work_order(green_space_id,maintenance_team_id,parent_work_order_id,work_type,due_at,"
                "completed_at,order_status,acceptance_result,acceptance_at,acceptor_user_account_id) "
                "VALUES (:green,:team,:parent,'PRUNE','2026-11-30 12:00:00',:done,:state,:result,:fixed,:actor)"
            )

            def sample(*, done=None, fixed=None, parent=None, state="ACCEPTED", team=order["maintenanceTeamId"]):
                return connection.execute(insert, {
                    "green": order["greenSpaceId"], "team": team, "parent": parent, "done": done, "state": state,
                    "fixed": fixed, "result": "PASS" if fixed else None, "actor": actor if fixed else None,
                }).lastrowid

            first = sample(done="2026-11-30 15:30:00", fixed="2026-11-30 15:59:59.999")
            late_pass = sample(done="2026-11-30 15:45:00", fixed="2026-11-30 16:00:00")
            sample(done="2026-11-30 16:00:00", fixed="2026-12-01 03:00:00")
            sample(state="VOID")
            sample(parent=first, state="PENDING_DISPATCH")
            sample(state="PENDING_DISPATCH", team=other)
            for work, hours in ((first, 1), (first, 2), (late_pass, 5)):
                connection.execute(text(
                    "INSERT INTO work_log(work_order_id,worker_user_account_id,started_at,ended_at,work_description,labor_hours) "
                    "VALUES (:order,:worker,'2026-11-30 10:00:00','2026-11-30 11:00:00','测试工时',:hours)"
                ), {"order": work, "worker": worker, "hours": hours})
        url = "/api/v1/reports/team-performance?start=2026-11-01&end=2026-11-30"
        scoped = crew.get(url)
        self.assertEqual(scoped.status_code, 200, scoped.get_json())
        main, rework = scoped.json["items"]
        self.assertEqual(scoped.json["asOf"], "2026-11-30T15:59:59.999+00:00")
        self.assertEqual((main["dueCount"], main["completedCount"], main["passedCount"]), (3, 2, 1))
        self.assertEqual((main["completionRate"], main["passRate"]), ("0.6667", "0.3333"))
        self.assertEqual((main["laborSampleCount"], main["averageLaborHours"]), (2, "4.00"))
        self.assertTrue(rework["isRework"])
        self.assertEqual((rework["dueCount"], rework["averageLaborHours"]), (1, None))
        self.assertEqual(len(agency.get(url).json["items"]), 3)
        self.assertEqual(crew.get(f"{url}&maintenanceTeamId={other}").json["items"], [])

    def test_work_order_notices_respect_twenty_four_hours_and_deduplicate_scans(self):
        agency, _, _, _, (path,) = self.active_orders(1)
        work = agency.get(path).json
        with self.engine.begin() as connection:
            now = self.clock.current.replace(tzinfo=None)
            insert = text(
                "INSERT INTO work_order(green_space_id,maintenance_team_id,work_type,due_at,dispatched_at,order_status) "
                "VALUES (:green,:team,'PRUNE',:due,:dispatched,:state)"
            )
            params = {"green": work["greenSpaceId"], "team": work["maintenanceTeamId"]}
            escalated = connection.execute(insert, params | {"due": now - timedelta(hours=24),
                                           "dispatched": None, "state": "PENDING_DISPATCH"}).lastrowid
            overdue_only = connection.execute(insert, params | {"due": now - timedelta(hours=24) + timedelta(milliseconds=1),
                                              "dispatched": None, "state": "PENDING_DISPATCH"}).lastrowid
            late_assignment = connection.execute(insert, params | {"due": now + timedelta(days=1),
                                                 "dispatched": now - timedelta(hours=24), "state": "DISPATCHED"}).lastrowid
            connection.execute(insert, params | {"due": now - timedelta(days=3), "dispatched": None, "state": "VOID"})
        for _ in range(2):
            result = self.app.test_cli_runner().invoke(args=["scan-work-order-notices"])
            self.assertEqual(result.exit_code, 0, (result.output, result.exception))
        response = agency.get("/api/v1/work-orders/overdue")
        self.assertEqual(response.status_code, 200, response.get_json())
        rows = {int(item["workOrderId"]): item for item in response.json["items"]}
        self.assertEqual(set(rows), {escalated, overdue_only, late_assignment})
        self.assertIsNotNone(rows[escalated]["escalatedAt"])
        self.assertIsNone(rows[overdue_only]["escalatedAt"])
        self.assertTrue(rows[overdue_only]["isOverdue"])
        self.assertIsNotNone(rows[late_assignment]["assignmentRemindedAt"])
        self.assertFalse(rows[late_assignment]["isOverdue"])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM work_order_notice"
            )).scalar_one(), 2)

    def monitoring_payload(self):
        resource, green_headers = self.login("test_resource")
        green = resource.post("/api/v1/green-spaces", headers=green_headers, json=self.green_space()).json["greenSpaceId"]
        with self.engine.begin() as connection:
            plant = connection.execute(text("INSERT INTO plant_species(species_name) VALUES ('测试植物')")).lastrowid
            pest = connection.execute(text(
                "INSERT INTO pest_species(chinese_name,occurrence_pattern,danger_grade) "
                "VALUES ('测试分类','测试记录','MEDIUM')"
            )).lastrowid
        return {"greenSpaceId": green, "plantSpeciesId": str(plant), "pestSpeciesId": str(pest),
                "severity": "MEDIUM", "observedAt": "2026-12-03T11:00:00+08:00"}

    def test_monitoring_accepts_independent_measurements_and_binds_image(self):
        body = self.monitoring_payload()
        technician, headers = self.login("test_pest_a")
        url = "/api/v1/pest-monitoring"
        self.assertEqual(technician.post(url, headers=headers, json=body).json["code"], "MEASUREMENT_REQUIRED")
        for key in ("greenSpaceId", "plantSpeciesId", "pestSpeciesId"):
            self.assertEqual(technician.post(url, headers=headers,
                                            json=body | {key: "999999999", "affectedPlantCount": 2}).status_code, 422)
        image = BytesIO()
        Image.new("RGB", (2, 2), "green").save(image, format="PNG")
        image.seek(0)
        upload = technician.post("/api/v1/attachments", headers=headers,
                                 data={"context": "pest_monitoring", "file": (image, "observation.png")})
        self.assertEqual(upload.status_code, 201, upload.get_json())
        photo = upload.json["attachmentId"]
        self.addCleanup((Path(os.environ["GARDEN_TEST_ATTACHMENT_DIR"]) / photo).unlink, missing_ok=True)
        by_area = technician.post(url, headers=headers, json=body | {"affectedAreaM2": "1.20", "attachmentId": photo})
        by_count = technician.post(url, headers=headers, json=body | {"affectedPlantCount": 3})
        self.assertEqual([by_area.status_code, by_count.status_code], [201, 201])
        item = technician.get(f"{url}/{by_area.json['pestMonitoringId']}").json
        self.assertEqual((item["affectedAreaM2"], item["affectedPlantCount"]), ("1.20", None))
        self.assertEqual(item["attachmentId"], photo)
        with technician.get(f"/api/v1/attachments/{photo}") as download:
            self.assertEqual(download.status_code, 200)
        count_item = technician.get(f"{url}/{by_count.json['pestMonitoringId']}").json
        self.assertEqual((count_item["affectedAreaM2"], count_item["affectedPlantCount"]), (None, 3))
        self.assertEqual(len(technician.get(url, query_string={"pestSpeciesId": body["pestSpeciesId"]}).json["items"]), 2)
        self.assertEqual(self.login("test_institution")[0].get(url).status_code, 403)

    def test_monitoring_review_requires_another_technician(self):
        observer, observer_headers = self.login("test_pest_a")
        reviewer, reviewer_headers = self.login("test_pest_b")
        base = "/api/v1/pest-monitoring"
        created = observer.post(base, headers=observer_headers, json=self.monitoring_payload() | {"affectedPlantCount": 5})
        self.assertEqual(created.status_code, 201, created.get_json())
        path = f"{base}/{created.json['pestMonitoringId']}"
        data = {"reviewStatus": "APPROVED"}
        denied = observer.post(f"{path}/review", headers=observer_headers, json=data)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json["code"], "SELF_REVIEW_FORBIDDEN")
        self.assertEqual(observer.get(path).json["reviewStatus"], "PENDING")
        approved = reviewer.post(f"{path}/review", headers=reviewer_headers, json=data)
        self.assertEqual(approved.status_code, 200, approved.get_json())
        self.assertEqual(reviewer.post(f"{path}/review", headers=reviewer_headers,
                                       json={"reviewStatus": "REJECTED"}).status_code, 409)
        saved = observer.get(path).json
        self.assertEqual(saved["reviewStatus"], "APPROVED")
        self.assertNotEqual(saved["reviewerUserAccountId"], saved["observerUserAccountId"])
        self.assertIsNotNone(saved["reviewedAt"])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM audit_event WHERE object_type='pest_monitoring' AND action_type='REVIEW'"
            )).scalar_one(), 1)

    def test_alert_rules_match_all_configured_conditions_and_keep_historical_snapshot(self):
        body = self.monitoring_payload()
        admin, admin_headers = self.login("test_admin")
        tech, headers = self.login("test_pest_a")
        rules = "/api/v1/pest-alert-rules"
        base_rule = {"pestSpeciesId": body["pestSpeciesId"]}
        conditions = [
            {"areaThresholdM2": "500", "plantCountThreshold": 30},
            {"severityCondition": "HEAVY"},
            {"areaThresholdM2": "1", "isEnabled": False},
        ]
        ids = []
        self.assertEqual(admin.post(rules, headers=admin_headers, json=base_rule).status_code, 422)
        for condition in conditions:
            response = admin.post(rules, headers=admin_headers, json=base_rule | condition)
            self.assertEqual(response.status_code, 201, response.get_json())
            ids.append(response.json["pestAlertRuleId"])
        self.assertEqual(tech.get(rules).status_code, 403)
        self.assertEqual(len(admin.get(rules).json["items"]), 3)
        monitoring = "/api/v1/pest-monitoring"
        measurements = [
            ({"affectedAreaM2": "500", "affectedPlantCount": 30}, ids[:1]),
            ({"affectedAreaM2": "500"}, []),
            ({"affectedAreaM2": "499.99", "affectedPlantCount": 30}, []),
            ({"affectedPlantCount": 1, "severity": "HEAVY"}, [ids[1]]),
            ({"affectedAreaM2": "500", "affectedPlantCount": 30, "severity": "HEAVY"}, ids[:2]),
        ]
        saved = []
        for features, expected in measurements:
            response = tech.post(monitoring, headers=headers, json=body | features)
            self.assertEqual(response.status_code, 201, response.get_json())
            alert = response.json["alert"]
            self.assertEqual(alert["triggered"], bool(expected))
            self.assertEqual([rule["pestAlertRuleId"] for rule in alert["matchedRules"]], expected)
            saved.append(response.json)
        self.assertEqual(admin.patch(f"{rules}/{ids[0]}", headers=admin_headers,
                                     json={"areaThresholdM2": "900"}).status_code, 200)
        latest = tech.post(monitoring, headers=headers, json=body | measurements[0][0])
        self.assertEqual(latest.status_code, 201, latest.get_json())
        self.assertFalse(latest.json["alert"]["triggered"])
        old = tech.get(f"{monitoring}/{saved[0]['pestMonitoringId']}").json
        self.assertEqual(old["alert"], saved[0]["alert"])
        self.assertEqual(old["alert"]["matchedRules"][0]["areaThresholdM2"], "500.00")

    def create_pest_observation(self, tech, headers):
        payload = self.monitoring_payload() | {"observedAt": "2026-11-01T11:00:00+08:00", "affectedPlantCount": 3}
        response = tech.post("/api/v1/pest-monitoring", headers=headers, json=payload)
        self.assertEqual(response.status_code, 201, response.get_json())
        return f"/api/v1/pest-monitoring/{response.json['pestMonitoringId']}/treatments"

    def test_treatment_inventory_and_repeat_warning_use_inclusive_configured_window(self):
        technician, headers = self.login("test_pest_a")
        institution, stock_headers = self.login("test_institution")
        base = self.create_pest_observation(technician, headers)
        with self.engine.begin() as connection:
            drug = connection.execute(text(
                "INSERT INTO pesticide(pesticide_name,stock_unit) VALUES ('合成测试药剂','L')"
            )).lastrowid
        restored = institution.post("/api/v1/inventory/replenishments", headers=stock_headers, json={
            "itemType": "pesticide", "itemId": str(drug), "quantity": "5", "reason": "测试补库",
        })
        self.assertEqual(restored.status_code, 201, restored.get_json())
        data = {"treatmentType": "CHEMICAL", "performedAt": "2026-11-26T11:00:00+08:00",
                "treatmentUnitName": "测试单位", "treatmentPlan": "合成测试方案",
                "pesticideId": str(drug), "doseQuantity": "1"}
        self.assertEqual(technician.post(base, headers=headers, json=data).status_code, 422)
        data["safetyIntervalDays"] = 1
        first = technician.post(base, headers=headers, json=data)
        self.assertEqual(first.status_code, 201, first.get_json())
        self.assertFalse(first.json["repeatWarning"]["triggered"])
        boundary = data | {"performedAt": "2026-12-03T11:00:00+08:00"}
        second = technician.post(base, headers=headers, json=boundary)
        self.assertEqual(second.status_code, 201, second.get_json())
        self.assertEqual(second.json["repeatWarning"]["previousTreatmentId"], first.json["pestTreatmentId"])
        self.assertEqual(second.json["repeatWarning"]["windowDays"], 7)
        self.app.config["GARDEN_REPEAT_PESTICIDE_DAYS"] = 2
        third = technician.post(base, headers=headers, json=data | {"performedAt": "2026-12-03T10:50:00+08:00"})
        self.assertEqual(third.status_code, 201, third.get_json())
        self.assertFalse(third.json["repeatWarning"]["triggered"])
        self.assertEqual(technician.post(base, headers=headers, json=boundary | {"doseQuantity": "3"}).status_code, 409)
        self.assertEqual(len(technician.get(base).json["items"]), 3)
        with self.engine.connect() as connection:
            self.assertEqual(str(connection.execute(text("SELECT stock_quantity FROM pesticide")).scalar_one()), "2.0000")
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM inventory_movement WHERE pest_treatment_id IS NOT NULL"
            )).scalar_one(), 3)

    def test_effect_review_uses_local_day_seven_fifteen_and_late_sixteen(self):
        technician, headers = self.login("test_pest_a")
        base = self.create_pest_observation(technician, headers)
        payload = {"treatmentType": "PHYSICAL", "performedAt": "2026-12-03T00:45:00+08:00",
                   "treatmentUnitName": "测试单位", "treatmentPlan": "合成测试方案"}
        ids = []
        for _ in range(3):
            created = technician.post(base, headers=headers, json=payload)
            self.assertEqual(created.status_code, 201, created.get_json())
            ids.append(created.json["pestTreatmentId"])
        self.clock.current = datetime(2026, 12, 9, 15, 59, 59, tzinfo=UTC)
        technician, headers = self.login("test_pest_a")
        result = {"effectResult": "EFFECTIVE"}
        requests = [f"/api/v1/pest-treatments/{identifier}/effect-review" for identifier in ids]
        self.assertEqual(technician.post(requests[0], headers=headers, json=result).status_code, 409)
        for when, request_url, is_late in (
            (datetime(2026, 12, 9, 16, 0, tzinfo=UTC), requests[0], False),
            (datetime(2026, 12, 17, 16, 0, tzinfo=UTC), requests[1], False),
            (datetime(2026, 12, 18, 16, 0, tzinfo=UTC), requests[2], True),
        ):
            self.clock.current = when
            technician, headers = self.login("test_pest_a")
            reviewed = technician.post(request_url, headers=headers, json=result)
            self.assertEqual(reviewed.status_code, 200, reviewed.get_json())
            self.assertIs(reviewed.json["effectReviewLate"], is_late)
            self.assertEqual(technician.post(request_url, headers=headers, json=result).status_code, 409)
        items = {item["pestTreatmentId"]: item for item in technician.get(base).json["items"]}
        self.assertEqual([items[identifier]["effectReviewLate"] for identifier in ids], [False, False, True])
        self.assertTrue(all(item["effectReviewedBy"] for item in items.values()))

    def test_pest_trends_count_approved_observations_once_and_include_actual_treatment_outcomes(self):
        tech, headers = self.login("test_pest_a")
        reviewer, reviewer_headers = self.login("test_pest_b")
        body = self.monitoring_payload() | {"affectedAreaM2": "50.25", "affectedPlantCount": 7,
                                            "observedAt": "2026-12-01T00:00:00+08:00"}
        base = "/api/v1/pest-monitoring"
        ids = []
        for _ in range(3):
            report = tech.post(base, headers=headers, json=body)
            self.assertEqual(report.status_code, 201, report.get_json())
            ids.append(report.json["pestMonitoringId"])
        for record, status in zip(ids, ("APPROVED", "REJECTED")):
            review = reviewer.post(f"{base}/{record}/review", headers=reviewer_headers, json={"reviewStatus": status})
            self.assertEqual(review.status_code, 200, review.get_json())
        treatments = []
        for record in (ids[0], ids[0], ids[2]):
            logged = tech.post(f"{base}/{record}/treatments", headers=headers, json={
                "treatmentType": "PHYSICAL", "performedAt": "2026-12-01T00:30:00+08:00",
                "treatmentUnitName": "合成作业单位", "treatmentPlan": "合成样例方案",
            })
            self.assertEqual(logged.status_code, 201, logged.get_json())
            treatments.append(logged.json["pestTreatmentId"])
        self.clock.current = datetime(2026, 12, 8, 3, tzinfo=UTC)
        tech, headers = self.login("test_pest_a")
        review = tech.post(f"/api/v1/pest-treatments/{treatments[0]}/effect-review",
                           headers=headers, json={"effectResult": "EFFECTIVE"})
        self.assertEqual(review.status_code, 200, review.get_json())
        url = "/api/v1/reports/pest-trends"
        report = tech.get(url, query_string={"year": 2026, "greenSpaceId": body["greenSpaceId"]})
        self.assertEqual(report.status_code, 200, report.get_json())
        row, = report.json["items"]
        self.assertEqual((row["month"], row["monitoringCount"], row["affectedAreaM2"], row["affectedPlantCount"]),
                         (12, 1, "50.25", 7))
        self.assertEqual((row["treatmentCount"], row["effectReviewCount"], row["effectiveCount"]), (3, 1, 1))
        self.assertEqual(tech.get(url, query_string={"year": 2025}).json["items"], [])

    def test_irrigation_facility_requires_valid_district_green_and_operating_status(self):
        resource, resource_headers = self.login("test_resource")
        green = resource.post("/api/v1/green-spaces", headers=resource_headers,
                              json=self.green_space()).json["greenSpaceId"]
        operator, headers = self.login("test_facility")
        url = "/api/v1/irrigation-facilities"
        data = {"greenSpaceId": green, "facilityType": "DRIP", "coverageAreaM2": "42.05",
                "commissionedAt": "2026-12-01T09:00:00+08:00"}
        self.assertEqual(operator.post(url, headers=headers, json=data | {"greenSpaceId": "999999"}).status_code, 422)
        self.assertEqual(operator.post(url, headers=headers, json=data | {"operatingStatus": "UNKNOWN"}).status_code, 422)
        self.assertEqual(resource.post(url, headers=resource_headers, json=data).status_code, 403)
        first = operator.post(url, headers=headers, json=data)
        second = operator.post(url, headers=headers, json=data | {"operatingStatus": "DISABLED"})
        self.assertEqual([first.status_code, second.status_code], [201, 201])
        self.assertNotEqual(first.json["irrigationFacilityId"], second.json["irrigationFacilityId"])
        path = f"{url}/{first.json['irrigationFacilityId']}"
        saved = operator.get(path).json
        self.assertEqual((saved["greenSpaceId"], saved["coverageAreaM2"], saved["operatingStatus"]), (green, "42.05", "NORMAL"))
        filtered, = operator.get(url, query_string={"greenSpaceId": green, "operatingStatus": "NORMAL"}).json["items"]
        self.assertEqual(filtered, saved)
        self.assertEqual(operator.delete(path, headers=headers).status_code, 405)

    def create_test_facility(self, operator, headers):
        resource, resource_headers = self.login("test_resource")
        green = resource.post("/api/v1/green-spaces", headers=resource_headers,
                              json=self.green_space()).json["greenSpaceId"]
        response = operator.post("/api/v1/irrigation-facilities", headers=headers, json={
            "greenSpaceId": green, "facilityType": "DRIP", "coverageAreaM2": "40",
            "commissionedAt": "2026-11-01T09:00:00+08:00",
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.json["irrigationFacilityId"]

    def test_suggestion_replays_inputs_and_thresholds_and_can_confirm_deferral(self):
        operator, headers = self.login("test_facility")
        facility = self.create_test_facility(operator, headers)
        index = "/api/v1/irrigation-suggestions"
        body = {"irrigationFacilityId": facility, "soilMoisturePct": "29.99", "forecastRainMm": "4.99",
                "inputSource": "SYNTHETIC"}
        first = operator.post(index, headers=headers, json=body)
        second = operator.post(index, headers=headers, json=body)
        self.assertEqual([first.status_code, second.status_code], [201, 201])
        self.assertTrue(first.json["shouldIrrigate"])
        self.assertEqual(first.json["evaluation"], second.json["evaluation"])
        for data in (body | {"soilMoisturePct": "30"}, body | {"forecastRainMm": "5"}):
            deferred = operator.post(index, headers=headers, json=data)
            self.assertEqual(deferred.status_code, 201, deferred.get_json())
            self.assertFalse(deferred.json["shouldIrrigate"])
        path = f"{index}/{deferred.json['irrigationSuggestionId']}"
        outsider, outsider_headers = self.login("test_resource")
        self.assertEqual(outsider.post(f"{path}/confirm", headers=outsider_headers).status_code, 403)
        result = operator.post(f"{path}/confirm", headers=headers)
        self.assertEqual(result.status_code, 200, result.get_json())
        self.assertEqual(operator.post(f"{path}/confirm", headers=headers).status_code, 409)
        self.assertIsNotNone(operator.get(path).json["confirmerUserAccountId"])
        missing = {key: value for key, value in body.items() if key != "forecastRainMm"}
        self.assertEqual(operator.post(index, headers=headers, json=missing).status_code, 422)
        self.app.config["GARDEN_IRRIGATION_SOIL_PCT"] = "25"
        changed = operator.post(index, headers=headers, json=body)
        self.assertEqual(changed.status_code, 201, changed.get_json())
        self.assertFalse(changed.json["shouldIrrigate"])
        preserved = operator.get(f"{index}/{first.json['irrigationSuggestionId']}").json
        self.assertTrue(preserved["shouldIrrigate"])
        self.assertEqual(preserved["evaluation"]["soilThresholdPct"], "30.00")

    def test_irrigation_logs_allow_manual_entry_and_only_one_eligible_suggestion_use(self):
        operator, headers = self.login("test_facility")
        first = self.create_test_facility(operator, headers)
        second = self.create_test_facility(operator, headers)
        suggestions = "/api/v1/irrigation-suggestions"
        choices = []
        for moisture in ("25", "35"):
            suggestion = operator.post(suggestions, headers=headers, json={
                "irrigationFacilityId": first, "soilMoisturePct": moisture, "forecastRainMm": "1",
                "inputSource": "MANUAL",
            })
            self.assertEqual(suggestion.status_code, 201, suggestion.get_json())
            choices.append(suggestion.json["irrigationSuggestionId"])
        valid, deferred = choices
        self.clock.advance(timedelta(minutes=10))
        url = "/api/v1/irrigation-logs"
        data = {"irrigationFacilityId": first, "waterVolumeM3": "1.25", "waterSourceType": "RECLAIMED",
                "irrigationMethod": "滴灌", "startedAt": "2026-12-03T03:10:00Z", "endedAt": "2026-12-03T03:10:00Z"}
        use_suggestion = data | {"irrigationSuggestionId": valid}
        self.assertEqual(operator.post(url, headers=headers, json=use_suggestion).status_code, 409)
        for identifier in choices:
            self.assertEqual(operator.post(f"{suggestions}/{identifier}/confirm", headers=headers).status_code, 200)
        wrong = operator.post(url, headers=headers, json=use_suggestion | {"irrigationFacilityId": second})
        self.assertEqual(wrong.status_code, 422)
        self.assertEqual(wrong.json["code"], "SUGGESTION_FACILITY_MISMATCH")
        self.assertEqual(operator.post(url, headers=headers, json=data | {"irrigationSuggestionId": deferred}).status_code, 409)
        self.assertEqual(operator.post(url, headers=headers, json=use_suggestion).status_code, 201)
        self.assertEqual(operator.post(url, headers=headers, json=use_suggestion).status_code, 409)
        self.assertEqual(operator.post(url, headers=headers, json=data | {"waterVolumeM3": "0"}).status_code, 201)
        manual, linked = operator.get(url, query_string={"irrigationFacilityId": first}).json["items"]
        self.assertIsNone(manual["irrigationSuggestionId"])
        self.assertEqual(manual["waterVolumeM3"], "0.0000")
        self.assertEqual(linked["irrigationSuggestionId"], valid)

    def test_multiple_irrigation_repairs_keep_facility_faulted_until_last_closes(self):
        operator, headers = self.login("test_facility")
        facility = self.create_test_facility(operator, headers)
        path = f"/api/v1/irrigation-facilities/{facility}"
        base = "/api/v1/facility-inspections"
        payload = {"irrigationFacilityId": facility, "inspectedAt": "2026-12-03T02:55:00Z",
                   "resolutionType": "REPAIR", "issueDescription": "合成故障描述"}
        open_repairs = []
        for _ in range(2):
            response = operator.post(base, headers=headers, json=payload)
            self.assertEqual(response.status_code, 201, response.get_json())
            self.assertEqual(response.json["operatingStatus"], "FAULT")
            open_repairs.append(response.json["facilityInspectionId"])
        data = {"repairCost": "10.25", "completedAt": "2026-12-03T03:00:00Z"}
        other_operator, other_headers = self.login("test_facility")
        barrier = Barrier(2)

        def close(client, token, identifier):
            barrier.wait(timeout=10)
            return client.post(f"{base}/{identifier}/complete-repair", headers=token, json=data)

        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(close, client, token, identifier) for (client, token), identifier in
                        zip(((operator, headers), (other_operator, other_headers)), open_repairs)]
            responses = [attempt.result(timeout=20) for attempt in attempts]
        for identifier, response in zip(open_repairs, responses):
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(operator.post(f"{base}/{identifier}/complete-repair", headers=headers, json=data).status_code, 409)
        self.assertEqual(sorted(response.json["operatingStatus"] for response in responses), ["FAULT", "NORMAL"])
        self.assertEqual(operator.get(path).json["operatingStatus"], "NORMAL")
        history = operator.get(base, query_string={"irrigationFacilityId": facility}).json
        self.assertEqual(history["nextInspectionDueAt"], "2026-12-10T02:55:00+00:00")
        self.assertEqual([record["repairCost"] for record in history["items"]], ["10.25", "10.25"])

    def test_monthly_water_uses_start_month_and_reports_null_for_zero_total(self):
        operator, headers = self.login("test_facility")
        first = self.create_test_facility(operator, headers)
        zero = self.create_test_facility(operator, headers)
        green = operator.get(f"/api/v1/irrigation-facilities/{first}").json["greenSpaceId"]
        other = operator.post("/api/v1/irrigation-facilities", headers=headers, json={
            "greenSpaceId": green, "facilityType": "PUMP", "coverageAreaM2": "40",
            "commissionedAt": "2026-11-01T09:00:00+08:00",
        })
        self.assertEqual(other.status_code, 201, other.get_json())
        second = other.json["irrigationFacilityId"]
        for facility, volume, source, start, end in (
            (first, "4", "RECLAIMED", "2026-11-30T23:59:00+08:00", "2026-12-01T00:30:00+08:00"),
            (second, "6", "TAP", "2026-11-30T22:00:00+08:00", "2026-11-30T23:00:00+08:00"),
            (second, "99", "RAIN", "2026-12-01T00:00:00+08:00", "2026-12-01T00:30:00+08:00"),
            (zero, "0", "RECLAIMED", "2026-11-30T22:00:00+08:00", "2026-11-30T23:00:00+08:00"),
        ):
            saved = operator.post("/api/v1/irrigation-logs", headers=headers, json={
                "irrigationFacilityId": facility, "irrigationMethod": "合成登记", "waterVolumeM3": volume,
                "waterSourceType": source, "startedAt": start, "endedAt": end,
            })
            self.assertEqual(saved.status_code, 201, saved.get_json())
        url = "/api/v1/reports/water-use"
        response = operator.get(url, query_string={"month": "2026-11"})
        self.assertEqual(response.status_code, 200, response.get_json())
        positive, empty = response.json["items"]
        self.assertEqual((positive["totalWaterVolumeM3"], positive["reclaimedWaterVolumeM3"],
                          positive["reclaimedRatio"], positive["facilityCount"]), ("10.0000", "4.0000", "0.4000", 2))
        self.assertIsNone(empty["reclaimedRatio"])
        dec, = operator.get(url, query_string={"month": "2026-12"}).json["items"]
        self.assertEqual(dec["totalWaterVolumeM3"], "99.0000")

    def test_public_catalog_limits_radius_fields_and_registered_target_types(self):
        resource, resource_headers = self.login("test_resource")
        agency, agency_headers = self.login("test_institution")
        operator, operator_headers = self.login("test_facility")
        green_url = "/api/v1/green-spaces"
        near = resource.post(green_url, headers=resource_headers,
                             json=self.green_space() | {"name": "测试近处绿地"}).json["greenSpaceId"]
        resource.post(green_url, headers=resource_headers,
                      json=self.green_space() | {"name": "测试远处绿地", "centerLongitude": "116.40"})
        ancient = resource.post("/api/v1/ancient-trees", headers=resource_headers, json={
            "speciesName": "测试古树", "treeAgeYears": 200, "protectionGrade": "SECOND", "growthStatus": "GOOD",
            "locationDescription": "测试内部详细位置", "ownershipUnitName": "测试内部单位", "recognizedDate": "2020-02-29",
        }).json["ancientTreeId"]
        facility = self.create_test_facility(operator, operator_headers)
        target = "/api/v1/admin/adoption-targets"
        choices = "/api/v1/admin/adoption-target-options"
        self.assertEqual(resource.post(target, headers=resource_headers,
                                       json={"targetType": "GREEN_SPACE", "targetId": near}).status_code, 403)
        self.assertEqual(resource.get(choices, query_string={"targetType": "GREEN_SPACE"}).status_code, 403)
        for kind, identifier in (("GREEN_SPACE", near), ("ANCIENT_TREE", ancient), ("FACILITY", facility)):
            offered = agency.get(choices, query_string={"targetType": kind}).json["items"]
            selected = next(item for item in offered if item["targetId"] == identifier)
            self.assertEqual(set(selected), {"targetId", "displayName"})
            result = agency.post(target, headers=agency_headers, json={"targetType": kind, "targetId": identifier})
            self.assertEqual(result.status_code, 201, result.get_json())
            remaining = agency.get(choices, query_string={"targetType": kind}).json["items"]
            self.assertNotIn(selected, remaining)
        self.assertEqual(agency.post(target, headers=agency_headers,
                                     json={"targetType": "ANCIENT_TREE", "targetId": "99999998"}).status_code, 422)
        anonymous = self.app.test_client()
        base = "/api/v1/public/green-spaces"
        coords = {"longitude": "116.100001", "latitude": "40.100001"}
        results = anonymous.get(base, query_string=coords)
        self.assertEqual(results.status_code, 200, results.get_json())
        self.assertEqual(results.json["radiusKm"], "3.00")
        close = next(item for item in results.json["items"] if item["name"] == "测试近处绿地")
        self.assertEqual(set(close), {"name", "spaceType", "districtName", "centerLongitude", "centerLatitude", "distanceKm"})
        self.assertEqual(close["distanceKm"], "0.000")
        self.assertNotIn("测试远处绿地", [item["name"] for item in results.json["items"]])
        self.assertEqual(anonymous.get(base, query_string=coords | {"radiusKm": "10.01"}).status_code, 422)
        self.assertEqual(anonymous.get("/public/green-spaces", query_string=coords).status_code, 200)
        public = anonymous.get("/api/v1/public/adoption-projects")
        self.assertEqual(public.status_code, 200, public.get_json())
        self.assertEqual({item["targetType"] for item in public.json["items"]}, {"GREEN_SPACE", "ANCIENT_TREE", "FACILITY"})
        self.assertTrue(all(set(item) == {"targetType", "targetId", "displayName"} for item in public.json["items"]))
        self.assertNotIn("测试内部详细位置", public.get_data(as_text=True))
        self.assertEqual(anonymous.get("/public/adoption-projects").status_code, 200)

    def public_green_target(self):
        resource, resource_headers = self.login("test_resource")
        agency, agency_headers = self.login("test_institution")
        identifier = resource.post("/api/v1/green-spaces", headers=resource_headers,
                                    json=self.green_space()).json["greenSpaceId"]
        target = {"targetType": "GREEN_SPACE", "targetId": identifier}
        result = agency.post("/api/v1/admin/adoption-targets", headers=agency_headers, json=target)
        self.assertEqual(result.status_code, 201, result.get_json())
        return target

    def test_adoption_application_is_bound_to_account_and_uses_registered_target(self):
        target = self.public_green_target()
        owner, headers = self.login("test_public_a")
        other, _ = self.login("test_public_b")
        anonymous = self.app.test_client()
        base = "/api/v1/adoption-applications"
        body = target | {"applicantType": "PERSON", "applicantName": "合成申请人", "contactInfo": "synthetic-contact",
                         "requestedTermYears": 2, "requestedAmount": "25.50"}
        self.assertEqual(anonymous.post(base, json=body).status_code, 401)
        self.assertEqual(owner.post(base, headers=headers, json=body | {"targetType": "FACILITY"}).status_code, 422)
        saved = owner.post(base, headers=headers, json=body)
        self.assertEqual(saved.status_code, 201, saved.get_json())
        identifier = saved.json["adoptionApplicationId"]
        path = f"{base}/{identifier}"
        detail = owner.get(path)
        self.assertEqual(detail.json["contactInfo"], body["contactInfo"])
        self.assertIn("no-store", detail.headers["Cache-Control"])
        self.assertEqual(other.get(path).status_code, 404)
        self.assertEqual(other.get(base).json["items"], [])
        self.assertNotIn("contactInfo", owner.get(base).json["items"][0])
        self.assertEqual(owner.get("/adoption-applications/new", query_string=target).status_code, 200)
        form = body | {"csrf_token": headers["X-CSRF-Token"]}
        result = owner.post("/adoption-applications", data=form, follow_redirects=True)
        self.assertEqual(result.status_code, 200)
        self.assertIn("待审", result.get_data(as_text=True))

    def test_institution_reviews_only_pending_adoption_and_preserves_decision(self):
        target = self.public_green_target()
        owner, headers = self.login("test_public_a")
        institution, admin_headers = self.login("test_institution")
        base = "/api/v1/adoption-applications"
        body = target | {"applicantType": "PERSON", "applicantName": "合成申请人", "contactInfo": "synthetic-contact",
                         "requestedTermYears": 2, "requestedAmount": "25.50"}
        applications = []
        for _ in range(2):
            result = owner.post(base, headers=headers, json=body)
            self.assertEqual(result.status_code, 201, result.get_json())
            applications.append(result.json["adoptionApplicationId"])
        queue = "/api/v1/admin/adoption-applications"
        self.assertEqual(owner.get(queue).status_code, 403)
        items = institution.get(queue, query_string={"reviewStatus": "PENDING"}).json["items"]
        self.assertEqual(len(items), 2)
        self.assertTrue(all("contactInfo" not in item for item in items))
        for identifier, decision in zip(applications, ("APPROVED", "REJECTED")):
            path = f"{base}/{identifier}"
            self.assertEqual(owner.post(f"{path}/review", headers=headers, json={"reviewStatus": decision}).status_code, 403)
            result = institution.post(f"{path}/review", headers=admin_headers, json={"reviewStatus": decision})
            self.assertEqual(result.status_code, 200, result.get_json())
            self.assertEqual(institution.post(f"{path}/review", headers=admin_headers,
                                              json={"reviewStatus": decision}).status_code, 409)
            self.assertEqual(owner.get(path).json["reviewStatus"], decision)
            self.assertIsNotNone(owner.get(path).json["reviewedAt"])
        self.assertEqual(institution.get(queue, query_string={"reviewStatus": "PENDING"}).json["items"], [])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text(
                "SELECT COUNT(*) FROM audit_event WHERE object_type='adoption_application' AND action_type='REVIEW'"
            )).scalar_one(), 2)

    def approved_adoption_applications(self, count):
        target = self.public_green_target()
        owner, headers = self.login("test_public_a")
        agency, agency_headers = self.login("test_institution")
        applications = []
        for _ in range(count):
            result = owner.post("/api/v1/adoption-applications", headers=headers, json=target | {
                "applicantType": "PERSON", "applicantName": "合成申请人", "contactInfo": "synthetic-contact",
                "requestedTermYears": 2, "requestedAmount": "25.50",
            })
            self.assertEqual(result.status_code, 201, result.get_json())
            path = f"/api/v1/adoption-applications/{result.json['adoptionApplicationId']}"
            self.assertEqual(agency.post(f"{path}/review", headers=agency_headers,
                                         json={"reviewStatus": "APPROVED"}).status_code, 200)
            applications.append(path)
        return agency, agency_headers, owner, headers, applications

    def test_agreement_signing_serializes_target_intervals_and_publication_has_only_allowed_fields(self):
        agency, headers, owner, _, (first, second) = self.approved_adoption_applications(2)
        second_agency, second_headers = self.login("test_institution")
        data = {"effectiveStartDate": "2026-12-04", "effectiveEndDate": "2027-12-04", "fulfillmentCycle": "QUARTER"}
        barrier = Barrier(2)

        def simultaneous_target(*args, **kwargs):
            barrier.wait(timeout=10)
            return load_target(*args, **kwargs)

        with patch("garden_app.adoption_agreements.load_target", side_effect=simultaneous_target), ThreadPoolExecutor(2) as pool:
            requests = [pool.submit(client.post, f"{path}/agreement", headers=token, json=data)
                        for client, token, path in ((agency, headers, first), (second_agency, second_headers, second))]
            attempts = [request.result(timeout=20) for request in requests]
        self.assertEqual(sorted(result.status_code for result in attempts), [201, 409])
        winner = next(i for i, result in enumerate(attempts) if result.status_code == 201)
        agreement = attempts[winner].json["adoptionAgreementId"]
        paths = [first, second]
        won, lost = paths[winner], paths[1 - winner]
        self.assertEqual(owner.get(f"{won}/agreement").json["agreedAmount"], "25.50")
        self.assertEqual(self.login("test_public_b")[0].get(f"{won}/agreement").status_code, 404)
        adjacent = data | {"effectiveStartDate": "2027-12-04", "effectiveEndDate": "2028-12-04"}
        self.assertEqual(agency.post(f"{won}/agreement", headers=headers, json=adjacent).status_code, 409)
        self.assertEqual(agency.post(f"{lost}/agreement", headers=headers, json=adjacent).status_code, 201)
        anon = self.app.test_client()
        catalog = "/api/v1/public/adoption-agreements"
        self.assertEqual(anon.get(catalog).json["items"], [])
        publication = agency.post(f"/api/v1/adoption-agreements/{agreement}/publish", headers=headers)
        self.assertEqual(publication.status_code, 200, publication.get_json())
        public, = anon.get(catalog).json["items"]
        self.assertEqual(set(public), {"targetType", "targetId", "displayName", "effectiveStartDate",
                                      "effectiveEndDate", "fulfillmentCycle"})
        self.assertEqual(anon.get("/public/adoption-agreements").status_code, 200)

    def test_fulfillment_period_follows_agreement_and_allows_multiple_methods_in_period(self):
        agency, headers, owner, owner_headers, (application,) = self.approved_adoption_applications(1)
        agreement = agency.post(f"{application}/agreement", headers=headers, json={
            "effectiveStartDate": "2026-01-31", "effectiveEndDate": "2026-11-01", "fulfillmentCycle": "QUARTER",
        })
        self.assertEqual(agreement.status_code, 201, agreement.get_json())
        url = f"/api/v1/adoption-agreements/{agreement.json['adoptionAgreementId']}/fulfillments"
        data = {"fulfilledAt": "2026-04-29T23:59:00+08:00", "fulfillmentMethod": "MONEY",
                "fulfillmentDetails": "合成履约记录"}
        self.assertEqual(owner.post(url, headers=owner_headers, json=data).status_code, 403)
        self.assertEqual(agency.post(url, headers=headers, json=data | {"cycleNumber": 2}).status_code, 422)
        for features, period in (
            ({}, 1), ({"fulfillmentMethod": "GOODS"}, 1), ({"fulfilledAt": "2026-04-30T00:00:00+08:00"}, 2),
            ({"fulfilledAt": "2026-10-31T08:00:00+08:00"}, 4),
        ):
            response = agency.post(url, headers=headers, json=data | features)
            self.assertEqual(response.status_code, 201, response.get_json())
            self.assertEqual(response.json["cycleNumber"], period)
        self.assertEqual(agency.post(url, headers=headers,
                                     json=data | {"fulfilledAt": "2026-11-01T00:00:00+08:00"}).status_code, 422)
        read = owner.get(url).json["items"]
        self.assertEqual([part["cycleNumber"] for part in read], [1, 1, 2, 4])
        self.assertEqual({part["fulfillmentMethod"] for part in read[:2]}, {"MONEY", "GOODS"})
        self.assertTrue(all(part["confirmerUserAccountId"] for part in read))
        self.assertEqual(self.login("test_public_b")[0].get(url).status_code, 404)

    def test_fulfillment_notices_only_apply_to_unfulfilled_periods_and_are_idempotent(self):
        agreements = []
        for _ in range(2):
            agency, headers, _, _, (application,) = self.approved_adoption_applications(1)
            response = agency.post(f"{application}/agreement", headers=headers, json={
                "effectiveStartDate": "2026-12-04", "effectiveEndDate": "2027-01-10", "fulfillmentCycle": "QUARTER",
            })
            self.assertEqual(response.status_code, 201, response.get_json())
            agreements.append(response.json["adoptionAgreementId"])
        self.clock.current = datetime(2027, 1, 2, 3, tzinfo=UTC)
        agency, headers = self.login("test_institution")
        owner, _ = self.login("test_public_a")
        url = "/api/v1/adoption-reminders"
        runner = self.app.test_cli_runner()
        first_scan = runner.invoke(args=["scan-fulfillment-reminders"])
        self.assertEqual(first_scan.exit_code, 0, (first_scan.output, first_scan.exception))
        self.assertEqual(owner.get(url).json["items"], [])
        data = {"fulfilledAt": "2027-01-01T00:00:00+08:00", "fulfillmentMethod": "GOODS",
                "fulfillmentDetails": "测试完成一期"}
        self.assertEqual(agency.post(f"/api/v1/adoption-agreements/{agreements[1]}/fulfillments",
                                     headers=headers, json=data).status_code, 201)
        self.clock.advance(timedelta(days=1))
        owner, _ = self.login("test_public_a")
        for _ in range(2):
            scan = runner.invoke(args=["scan-fulfillment-reminders"])
            self.assertEqual(scan.exit_code, 0, (scan.output, scan.exception))
        item, = owner.get(url).json["items"]
        self.assertEqual((item["adoptionAgreementId"], item["cycleNumber"], item["dueDate"]),
                         (agreements[0], 1, "2027-01-10"))
        self.assertEqual(owner.get("/adoption-reminders").status_code, 200)
        self.assertEqual(self.login("test_public_b")[0].get(url).json["items"], [])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM fulfillment_reminder")).scalar_one(), 1)

    def test_feedback_soft_duplicate_and_agency_closure(self):
        owner, headers = self.login("test_public_a")
        other, other_headers = self.login("test_public_b")
        agency, agency_headers = self.login("test_institution")
        base = "/api/v1/feedback"
        body = {"reporterName": "合成用户", "contactInfo": "synthetic", "feedbackType": "FACILITY",
                "locationDescription": "Ａ区　北门"}
        self.assertEqual(self.app.test_client().post(base, json=body).status_code, 401)
        first = owner.post(base, headers=headers, json=body)
        self.assertEqual(first.status_code, 201, first.get_json())
        self.assertFalse(first.json["possibleDuplicate"])
        duplicate = owner.post(base, headers=headers, json=body | {"locationDescription": "a区 北门"})
        self.assertEqual(duplicate.status_code, 201)
        self.assertTrue(duplicate.json["possibleDuplicate"])
        unrelated = other.post(base, headers=other_headers, json=body)
        self.assertFalse(unrelated.json["possibleDuplicate"])
        path = f"{base}/{first.json['publicFeedbackId']}"
        with self.engine.begin() as connection:
            with self.assertRaises(DBAPIError):
                connection.execute(text(
                    "UPDATE public_feedback SET handling_status='CLOSED',reply_text='合成测试' "
                    "WHERE public_feedback_id=:id"
                ), {"id": first.json["publicFeedbackId"]})
        self.assertEqual(other.get(path).status_code, 404)
        self.assertEqual(owner.post(f"{path}/close", headers=headers, json={"replyText": "合成回复"}).status_code, 403)
        self.assertEqual(agency.post(f"{path}/close", headers=agency_headers,
                                     json={"replyText": "合成回复"}).json["code"], "HANDLING_LOG_REQUIRED")
        self.assertEqual(agency.post(f"{path}/assignments", headers=agency_headers,
                                     json={"responsibleUnitName": "测试单位"}).status_code, 200)
        logged = agency.post(f"{path}/handling-logs", headers=agency_headers,
                             json={"handledAt": self.clock.current.isoformat(), "handlingDetails": "合成核查"})
        self.assertEqual(logged.status_code, 201, logged.get_json())
        self.assertNotIn("handlingLogs", owner.get(path).json)
        self.assertEqual(agency.get(path).json["handlingLogs"][0]["handlingDetails"], "合成核查")
        self.assertEqual(agency.post(f"{path}/close", headers=agency_headers, json={"replyText": "  "}).status_code, 422)
        other_agency, other_agency_headers = self.login("test_institution")
        barrier = Barrier(2)

        def close(client, token, reply):
            barrier.wait(timeout=10)
            return client.post(f"{path}/close", headers=token, json={"replyText": reply})

        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(close, client, token, reply) for client, token, reply in
                        ((agency, agency_headers, "合成回复一"), (other_agency, other_agency_headers, "合成回复二"))]
            responses = [attempt.result(timeout=20) for attempt in attempts]
        self.assertEqual(sorted(response.status_code for response in responses), [200, 409])
        winner = "合成回复一" if responses[0].status_code == 200 else "合成回复二"
        self.assertEqual(owner.get(path).json["replyText"], winner)

    def test_reversal_preserves_consumption_and_refunds_only_once(self):
        agency, agency_headers, crew, headers, (order,) = self.active_orders(1)
        with self.engine.begin() as connection:
            material = connection.execute(text(
                "INSERT INTO material(material_name,stock_unit) VALUES ('测试冲销','kg')"
            )).lastrowid
        stock = "/api/v1/inventory"
        stocked = agency.post(f"{stock}/replenishments", headers=agency_headers,
                              json={"itemType": "material", "itemId": str(material), "quantity": "10", "reason": "测试"})
        self.assertEqual(stocked.status_code, 201, stocked.get_json())
        logged = crew.post(f"{order}/work-logs", headers=headers, json={
            "startedAt": "2026-12-03T03:00:00Z", "endedAt": "2026-12-03T03:05:00Z",
            "workDescription": "合成作业", "laborHours": "0.10",
            "materials": [{"materialId": str(material), "quantity": "7", "unitPrice": "1"}],
        })
        self.assertEqual(logged.status_code, 201, logged.get_json())
        original = agency.get(f"{stock}/movements").json["items"][0]["movementId"]
        reversal = f"{stock}/movements/{original}/reversal"
        self.assertEqual(crew.post(reversal, headers=headers, json={"reason": "测试"}).status_code, 403)
        other_agency, other_headers = self.login("test_institution")
        barrier = Barrier(2)

        def reverse(client, token):
            barrier.wait(timeout=10)
            return client.post(reversal, headers=token, json={"reason": "测试冲销"})

        with ThreadPoolExecutor(2) as pool:
            attempts = [pool.submit(reverse, client, token) for client, token in
                        ((agency, agency_headers), (other_agency, other_headers))]
            responses = [attempt.result(timeout=20) for attempt in attempts]
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        result = next(response for response in responses if response.status_code == 201)
        self.assertEqual(result.json["stockQuantity"], "10.0000")
        self.assertEqual(agency.post(reversal, headers=agency_headers, json={"reason": "重复"}).status_code, 409)
        self.assertEqual(crew.get(f"{order}/work-logs").json["items"][0]["materials"][0]["quantity"], "7.0000")

    def test_five_business_lines_reference_one_green_space(self):
        from sqlalchemy.exc import IntegrityError

        district_admin, agency_headers, _, _, (order,) = self.active_orders(1)
        green_id = district_admin.get(order).json["greenSpaceId"]
        operator, operator_headers = self.login("test_facility")
        technician, tech_headers = self.login("test_pest_a")
        public, public_headers = self.login("test_public_a")
        with self.engine.begin() as connection:
            plant = connection.execute(text("INSERT INTO plant_species(species_name) VALUES ('联动测试植物')")).lastrowid
            pest = connection.execute(text(
                "INSERT INTO pest_species(chinese_name,occurrence_pattern,danger_grade) VALUES ('联动测试','合成','LIGHT')"
            )).lastrowid
        observation = technician.post("/api/v1/pest-monitoring", headers=tech_headers, json={
            "greenSpaceId": green_id, "plantSpeciesId": str(plant), "pestSpeciesId": str(pest), "severity": "LIGHT",
            "observedAt": self.clock.current.isoformat(), "affectedPlantCount": 2,
        })
        self.assertEqual(observation.status_code, 201, observation.get_json())
        facility = operator.post("/api/v1/irrigation-facilities", headers=operator_headers, json={
            "greenSpaceId": green_id, "facilityType": "DRIP", "coverageAreaM2": "42",
            "commissionedAt": "2026-11-01T09:00:00+08:00",
        })
        self.assertEqual(facility.status_code, 201, facility.get_json())
        target = {"targetType": "GREEN_SPACE", "targetId": green_id}
        registered = district_admin.post("/api/v1/admin/adoption-targets", headers=agency_headers, json=target)
        self.assertEqual(registered.status_code, 201, registered.get_json())
        applied = public.post("/api/v1/adoption-applications", headers=public_headers, json=target | {
            "applicantType": "PERSON", "applicantName": "合成用户", "contactInfo": "synthetic-contact",
            "requestedTermYears": 1, "requestedAmount": "5",
        })
        self.assertEqual(applied.status_code, 201, applied.get_json())
        page = district_admin.get("/operations")
        self.assertEqual(page.status_code, 200)
        self.assertIn("验收工单", page.get_data(as_text=True))
        self.assertNotIn("上报植保监测", page.get_data(as_text=True))
        self.assertEqual(public.get("/operations").status_code, 403)
        self.assertEqual(self.app.test_client().get("/public/adoption-projects").status_code, 200)
        with self.engine.begin() as connection:
            links = connection.execute(text(
                "SELECT COUNT(DISTINCT g.green_space_id),COUNT(*) FROM green_space g "
                "JOIN work_order w USING (green_space_id) JOIN pest_monitoring m USING (green_space_id) "
                "JOIN irrigation_facility f USING (green_space_id) JOIN adoption_target a USING (green_space_id) "
                "JOIN adoption_application x ON x.target_type=a.target_type AND x.target_id=a.target_id "
                "WHERE g.green_space_id=:id"
            ), {"id": green_id}).one()
            self.assertEqual(tuple(links), (1, 1))
            with self.assertRaises(IntegrityError):
                connection.execute(text("DELETE FROM green_space WHERE green_space_id=:id"), {"id": green_id})

            statements = (Path(__file__).resolve().parents[1] / "sql" / "course_queries.sql").read_text(encoding="utf-8")
            queries = []
            for statement in "\n".join(line for line in statements.splitlines() if not line.startswith("--")).split(";"):
                if not statement.strip():
                    continue
                result = connection.execute(text(statement.strip()))
                if result.returns_rows:
                    queries.append(result.all())
            self.assertEqual(len(queries), 30)
            for index in range(0, len(queries), 2):
                with self.subTest(course_query_pair=index // 2 + 1):
                    self.assertEqual(queries[index], queries[index + 1])
            view_columns = connection.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema=DATABASE() "
                "AND table_name='v_public_adoption' ORDER BY ordinal_position"
            )).scalars().all()
            self.assertEqual(view_columns, ["target_type", "target_id", "display_name", "effective_start_date",
                                            "effective_end_date", "fulfillment_cycle"])
            self.assertEqual(len(connection.exec_driver_sql("CALL sp_irrigation_open_faults()").all()), 0)
