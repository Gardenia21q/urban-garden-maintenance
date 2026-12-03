"""Record inspections and close repairs without overlooking other open faults."""

from datetime import UTC, timedelta
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text

from .access import FACILITY, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .irrigation_facilities import require_facility
from .irrigation_suggestions import suggestion_time
from .resource_input import choice, fixed, required_text, timestamp

bp = Blueprint("facility_inspections", __name__, url_prefix="/api/v1/facility-inspections")


def _iso(value):
    return value.replace(tzinfo=UTC).isoformat() if value is not None else None


@bp.get("")
def history():
    require_user(FACILITY)
    facility = parse_id(request.args.get("irrigationFacilityId"))
    try:
        days = int(current_app.config["GARDEN_IRRIGATION_INSPECTION_DAYS"])
    except ValueError:
        abort(503)
    if not 1 <= days <= 3650:
        abort(503)
    with app_database_engine().connect() as connection:
        row = require_facility(connection, facility)
        records = connection.execute(text(
            "SELECT * FROM facility_inspection WHERE irrigation_facility_id=:id "
            "ORDER BY inspected_at DESC,facility_inspection_id DESC LIMIT 100"
        ), {"id": facility}).all()
        next_due = (records[0].inspected_at if records else row.commissioned_at) + timedelta(days=days)
        items = [{
            "facilityInspectionId": str(item.facility_inspection_id), "inspectedAt": _iso(item.inspected_at),
            "inspectorUserAccountId": str(item.inspector_user_account_id), "issueDescription": item.issue_description,
            "resolutionType": item.resolution_type, "repairCost": str(item.repair_cost) if item.repair_cost is not None else None,
            "completedAt": _iso(item.completed_at),
        } for item in records]
    return jsonify(items=items, nextInspectionDueAt=_iso(next_due), inspectionIntervalDays=days)


@bp.post("")
def inspect_facility():
    actor = require_user(FACILITY)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    required = {"irrigationFacilityId", "inspectedAt", "resolutionType"}
    if not required <= data.keys() or data.keys() - (required | {"issueDescription"}):
        abort(422)
    facility = parse_id(data["irrigationFacilityId"])
    resolution = choice(data["resolutionType"], ("ON_SITE", "REPAIR", "NONE"))
    issue = data.get("issueDescription")
    if resolution in ("ON_SITE", "REPAIR") or issue is not None:
        issue = required_text(issue, 16000)
    occurred = suggestion_time()
    inspected = timestamp(data["inspectedAt"])
    if inspected.year < 1000 or inspected > occurred.replace(tzinfo=None):
        abort(422)
    actor_id = int(actor["userAccountId"])
    with app_database_engine().begin() as connection:
        row = require_facility(connection, facility, lock="FOR UPDATE OF f")
        if inspected < row.commissioned_at:
            abort(422)
        inspection = connection.execute(text(
            "INSERT INTO facility_inspection(irrigation_facility_id,inspected_at,inspector_user_account_id,"
            "issue_description,resolution_type,completed_at) VALUES (:id,:at,:actor,:issue,:type,:done)"
        ), {"id": facility, "at": inspected, "actor": actor_id, "issue": issue, "type": resolution,
            "done": inspected if resolution == "ON_SITE" else None}).lastrowid
        status = row.operating_status
        if resolution == "REPAIR" and status == "NORMAL":
            status = "FAULT"
            connection.execute(text(
                "UPDATE irrigation_facility SET operating_status='FAULT' WHERE irrigation_facility_id=:id"
            ), {"id": facility})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="INSPECT",
                     object_type="facility_inspection", object_id=inspection, changes={"operating_status": status})
    return jsonify(facilityInspectionId=str(inspection), operatingStatus=status), 201


@bp.post("/<identifier>/complete-repair")
def complete_repair(identifier: str):
    actor = require_user(FACILITY)
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != {"completedAt", "repairCost"}:
        abort(422)
    inspection = parse_id(identifier)
    completed = timestamp(data["completedAt"])
    cost = fixed(data["repairCost"], 12, 2, minimum=Decimal(0))
    occurred = suggestion_time()
    if completed > occurred.replace(tzinfo=None):
        abort(422)
    with app_database_engine().begin() as connection:
        facility = connection.execute(text(
            "SELECT irrigation_facility_id FROM facility_inspection WHERE facility_inspection_id=:id"
        ), {"id": inspection}).scalar_one_or_none()
        if facility is None:
            abort(404)
        row = require_facility(connection, facility, lock="FOR UPDATE OF f")
        repair = connection.execute(text(
            "SELECT resolution_type,inspected_at,completed_at FROM facility_inspection "
            "WHERE facility_inspection_id=:id FOR UPDATE"
        ), {"id": inspection}).one()
        if repair.resolution_type != "REPAIR" or repair.completed_at is not None:
            abort(409)
        if completed < repair.inspected_at:
            abort(422)
        connection.execute(text(
            "UPDATE facility_inspection SET repair_cost=:cost,completed_at=:now WHERE facility_inspection_id=:id"
        ), {"id": inspection, "cost": cost, "now": completed})
        unresolved = connection.execute(text(
            "SELECT 1 FROM facility_inspection WHERE irrigation_facility_id=:id "
            "AND resolution_type='REPAIR' AND completed_at IS NULL LIMIT 1 FOR UPDATE"
        ), {"id": facility}).first()
        status = row.operating_status
        if status == "FAULT" and unresolved is None:
            status = "NORMAL"
            connection.execute(text(
                "UPDATE irrigation_facility SET operating_status='NORMAL' WHERE irrigation_facility_id=:id"
            ), {"id": facility})
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=occurred, action="COMPLETE_REPAIR",
                     object_type="facility_inspection", object_id=inspection, changes={"operating_status": status})
    return jsonify(facilityInspectionId=identifier, operatingStatus=status)
