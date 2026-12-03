"""Current annual resource statistics and published snapshots."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
import json

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from .access import RESOURCE, require_user
from .audit import record_event
from .auth import CSRF_COOKIE, cookie_token, require_csrf
from .database import app_database_engine
from .green_spaces import GRADES
from .resource_input import choice

bp = Blueprint("resource_ledger", __name__)
LOCAL_TIME = timezone(timedelta(hours=8))


def _district() -> str:
    district = current_app.config["GARDEN_DISTRICT_NAME"]
    if not district:
        abort(503)
    return district


def _year(value) -> int:
    if type(value) is int and 1000 <= value <= 9999:
        return value
    if isinstance(value, str) and len(value) == 4 and value.isascii() and value.isdecimal():
        return _year(int(value))
    abort(422)


def _aggregate(connection: Connection, *, district: str, occurred: datetime) -> dict:
    today = occurred.astimezone(LOCAL_TIME).date()
    values = {"year": today.year, "district": district, "today": today}
    green = {row.maintenance_grade: row for row in connection.execute(text(
        "SELECT maintenance_grade, COUNT(*) AS greens, SUM(area_m2) AS area "
        "FROM green_space WHERE established_year<=:year "
        "AND CAST(district_name AS BINARY)=CAST(:district AS BINARY) GROUP BY maintenance_grade"
    ), values)}
    trees = {bool(row.unassigned): row.trees for row in connection.execute(text(
        "SELECT t.green_space_id IS NULL AS unassigned, COUNT(*) AS trees FROM ancient_tree t "
        "LEFT JOIN green_space g USING (green_space_id) WHERE t.recognized_date<=:today AND ("
        "t.green_space_id IS NULL OR (g.established_year<=:year "
        "AND CAST(g.district_name AS BINARY)=CAST(:district AS BINARY))) GROUP BY unassigned"
    ), values)}
    grades = [
        {"maintenanceGrade": grade, "greenSpaceCount": green[grade].greens if grade in green else 0,
         "areaM2": f"{green[grade].area:.2f}" if grade in green else "0.00"}
        for grade in GRADES
    ]
    return {
        "year": today.year, "districtName": district, "asOfDate": today.isoformat(), "byMaintenanceGrade": grades,
        "greenSpaceCount": sum(row.greens for row in green.values()),
        "greenSpaceAreaM2": f"{sum((row.area for row in green.values()), Decimal(0)):.2f}",
        "ancientTreeCount": trees.get(False, 0) + trees.get(True, 0),
        "unassignedAncientTreeCount": trees.get(True, 0),
    }


@bp.get("/api/v1/reports/resource-ledger")
@bp.get("/reports/resource-ledger")
def ledger():
    require_user(RESOURCE)
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    current_year = occurred.astimezone(LOCAL_TIME).year
    year = _year(request.args.get("year", current_year))
    view = choice(request.args.get("view", "draft" if year == current_year else "published"), ("draft", "published"))
    district = _district()
    with app_database_engine().connect() as connection:
        if view == "draft":
            if year != current_year:
                abort(422)
            report = _aggregate(connection, district=district, occurred=occurred)
        else:
            row = connection.execute(text(
                "SELECT resource_ledger_snapshot_id,report_data,published_at FROM resource_ledger_snapshot "
                "WHERE report_year=:year AND district_name=:district"
            ), {"year": year, "district": district}).first()
            if row is None:
                abort(404)
            report = json.loads(row.report_data) | {
                "snapshotId": str(row.resource_ledger_snapshot_id),
                "publishedAt": row.published_at.replace(tzinfo=UTC).isoformat(timespec="milliseconds"),
            }
    if request.path.startswith("/api/"):
        return jsonify(report | {"view": view})
    return render_template("resource_ledger.html", report=report, view=view, current_year=current_year,
                           csrf=cookie_token(CSRF_COOKIE))


@bp.post("/api/v1/reports/resource-ledger/snapshots")
@bp.post("/reports/resource-ledger/snapshots")
def publish():
    actor = require_user(RESOURCE)
    is_api = request.path.startswith("/api/")
    if is_api:
        require_csrf(request.headers.get("X-CSRF-Token"))
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400)
    else:
        data = request.form.to_dict()
        require_csrf(data.pop("csrf_token", None))
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    if data.keys() != {"year"} or _year(data["year"]) != occurred.astimezone(LOCAL_TIME).year:
        abort(422)
    district = _district()
    try:
        with app_database_engine().begin() as connection:
            report = _aggregate(connection, district=district, occurred=occurred)
            actor_id = int(actor["userAccountId"])
            snapshot = connection.execute(text(
                "INSERT INTO resource_ledger_snapshot(report_year,district_name,published_by,published_at,report_data) "
                "VALUES (:year,:district,:actor,:now,:report)"
            ), {"year": report["year"], "district": district, "actor": actor_id,
                "now": occurred.replace(tzinfo=None), "report": json.dumps(report, ensure_ascii=False)}).lastrowid
            record_event(connection, operator_id=actor_id, occurred_at=occurred, action="PUBLISH",
                         object_type="resource_ledger_snapshot", object_id=snapshot, changes={})
    except IntegrityError as error:
        if error.orig.args[0] != 1062:
            raise
        abort(409)
    if is_api:
        return jsonify(snapshotId=str(snapshot), year=report["year"]), 201
    return redirect(url_for("resource_ledger.ledger", year=report["year"], view="published"), 303)
