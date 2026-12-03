"""Approve or reject recorded changes to protected green-space fields."""

from datetime import UTC
from decimal import Decimal
import json

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import RESOURCE, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .green_spaces import GRADES, boundary_json
from .resource_input import choice, fixed

bp = Blueprint("green_changes", __name__, url_prefix="/api/v1")
COLUMNS = {
    "areaM2": "area_m2", "maintenanceGrade": "maintenance_grade",
    "boundary": "boundary_data", "maintenanceUnitId": "maintenance_unit_id",
}


def _unit_exists(connection: Connection, unit: str) -> None:
    if connection.execute(text(
        "SELECT 1 FROM maintenance_unit WHERE maintenance_unit_id=:unit FOR SHARE"
    ), {"unit": unit}).first() is None:
        abort(422)


def _json_body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


@bp.patch("/green-spaces/<identifier>")
def request_change(identifier: str):
    actor = require_user(RESOURCE)
    require_csrf(request.headers.get("X-CSRF-Token"))
    green = parse_id(identifier)
    data = _json_body()
    if not data or data.keys() - COLUMNS.keys():
        abort(422)
    proposed = dict(data)
    if "areaM2" in data:
        proposed["areaM2"] = f"{fixed(data['areaM2'], 12, 2, minimum=Decimal('0.01')):.2f}"
    if "maintenanceGrade" in data:
        proposed["maintenanceGrade"] = choice(data["maintenanceGrade"], GRADES)
    if "boundary" in data:
        boundary_json(data["boundary"])
    if "maintenanceUnitId" in data:
        proposed["maintenanceUnitId"] = str(parse_id(data["maintenanceUnitId"]))
    actor_id = int(actor["userAccountId"])
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    now = occurred.replace(tzinfo=None, microsecond=occurred.microsecond // 1000 * 1000)
    with app_database_engine().begin() as connection:
        if "maintenanceUnitId" in proposed:
            _unit_exists(connection, proposed["maintenanceUnitId"])
        row = connection.execute(text(
            "SELECT record_version, area_m2, maintenance_grade, boundary_data, maintenance_unit_id "
            "FROM green_space WHERE green_space_id=:green FOR UPDATE"
        ), {"green": green}).mappings().first()
        if row is None:
            abort(404)
        previous = {
            "areaM2": str(row["area_m2"]), "maintenanceGrade": row["maintenance_grade"],
            "boundary": json.loads(row["boundary_data"]) if row["boundary_data"] is not None else None,
            "maintenanceUnitId": str(row["maintenance_unit_id"]),
        }
        difference = {key: value for key, value in proposed.items() if value != previous[key]}
        if not difference:
            abort(422)
        change = connection.execute(text(
            "INSERT INTO green_space_change(green_space_id,base_version,previous_values,proposed_values,"
            "requested_by,requested_at) VALUES (:green,:version,:previous,:proposed,:actor,:now)"
        ), {"green": green, "version": row["record_version"], "actor": actor_id, "now": now,
            "previous": json.dumps({key: previous[key] for key in difference}, allow_nan=False),
            "proposed": json.dumps(difference, allow_nan=False)}).lastrowid
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="REQUEST_CHANGE",
                     object_type="green_space_change", object_id=change, changes={"review_status": "PENDING"})
    return jsonify(greenSpaceChangeId=str(change), reviewStatus="PENDING"), 201


@bp.get("/green-spaces/<identifier>/changes")
def changes(identifier: str):
    require_user(RESOURCE)
    green = parse_id(identifier)
    with app_database_engine().connect() as connection:
        if connection.execute(text("SELECT 1 FROM green_space WHERE green_space_id=:green"),
                              {"green": green}).first() is None:
            abort(404)
        rows = connection.execute(text(
            "SELECT green_space_change_id,previous_values,proposed_values,review_status,requested_by,"
            "requested_at,reviewed_by,reviewed_at FROM green_space_change WHERE green_space_id=:green "
            "ORDER BY green_space_change_id DESC LIMIT 100"
        ), {"green": green}).mappings()
        items = [
            {"greenSpaceChangeId": str(row["green_space_change_id"]), "reviewStatus": row["review_status"],
             "previousValues": json.loads(row["previous_values"]), "proposedValues": json.loads(row["proposed_values"]),
             "requestedBy": str(row["requested_by"]), "requestedAt": row["requested_at"].replace(tzinfo=UTC).isoformat(),
             "reviewedBy": str(row["reviewed_by"]) if row["reviewed_by"] is not None else None,
             "reviewedAt": row["reviewed_at"].replace(tzinfo=UTC).isoformat() if row["reviewed_at"] else None}
            for row in rows
        ]
    return jsonify(items=items)


@bp.post("/green-space-changes/<identifier>/review")
def review(identifier: str):
    actor = require_user(RESOURCE)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = _json_body()
    if data.keys() != {"reviewStatus"}:
        abort(422)
    decision = choice(data["reviewStatus"], ("APPROVED", "REJECTED"))
    change = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT green_space_id,base_version,proposed_values,review_status,requested_at FROM green_space_change "
            "WHERE green_space_change_id=:id FOR UPDATE"
        ), {"id": change}).mappings().first()
        if row is None:
            abort(404)
        now = occurred.replace(tzinfo=None, microsecond=occurred.microsecond // 1000 * 1000)
        if row["review_status"] != "PENDING" or now < row["requested_at"]:
            abort(409)
        if decision == "APPROVED":
            proposed = json.loads(row["proposed_values"])
            if "maintenanceUnitId" in proposed:
                _unit_exists(connection, proposed["maintenanceUnitId"])
            if "boundary" in proposed:
                proposed["boundary"] = boundary_json(proposed["boundary"])
            assignments = ", ".join(f"{COLUMNS[key]}=:{key}" for key in proposed)
            updated = connection.execute(text(
                f"UPDATE green_space SET {assignments}, record_version=record_version+1 "
                "WHERE green_space_id=:green AND record_version=:version"
            ), proposed | {"green": row["green_space_id"], "version": row["base_version"]})
            if updated.rowcount != 1:
                abort(409)
        connection.execute(text(
            "UPDATE green_space_change SET review_status=:state, reviewed_at=:now, reviewed_by=:actor "
            "WHERE green_space_change_id=:id"
        ), {"id": change, "state": decision, "now": now, "actor": actor_id})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="REVIEW_CHANGE",
                     object_type="green_space_change", object_id=change, changes={"review_status": decision})
    return jsonify(greenSpaceChangeId=identifier, reviewStatus=decision)
