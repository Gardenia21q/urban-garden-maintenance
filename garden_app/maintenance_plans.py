"""Institutional creation and review of maintenance plans."""

from datetime import UTC
from decimal import Decimal

from flask import Blueprint, abort, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from .access import INSTITUTION, require_user
from .accounts import parse_id
from .audit import record_event
from .auth import require_csrf
from .database import app_database_engine
from .resource_input import choice, fixed

bp = Blueprint("maintenance_plans", __name__, url_prefix="/api/v1/maintenance-plans")
WORK_TYPES = ("PRUNE", "WEED", "FERTILIZE", "REPLANT", "CLEAN", "COLD_PROTECTION")
REVIEW_DECISIONS = ("APPROVED", "REJECTED")
DISTRICT_FILTER = "CAST(g.district_name AS BINARY)=CAST(:district AS BINARY)"


def institution_district() -> str:
    district = current_app.config["GARDEN_DISTRICT_NAME"]
    if not district:
        abort(503)
    return district


def require_plan_for_order(connection: Connection, plan_id: int, green_id: int) -> None:
    """Verify and lock a plan inside the transaction that will link an order."""
    if not connection.in_transaction():
        raise ValueError("Source-plan validation requires the order transaction.")
    row = connection.execute(text(
        "SELECT green_space_id,review_status,is_active FROM maintenance_plan "
        "WHERE maintenance_plan_id=:id FOR SHARE"
    ), {"id": plan_id}).first()
    if row is None or row.green_space_id != green_id:
        abort(422)
    if row.review_status != "APPROVED" or not row.is_active:
        abort(409)


def _data(expected: set[str]) -> dict:
    require_csrf(request.headers.get("X-CSRF-Token"))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    if data.keys() != expected:
        abort(422)
    return data


@bp.get("")
def list_plans():
    require_user(INSTITUTION)
    params = {"district": institution_district()}
    conditions = [DISTRICT_FILTER]
    for name, column in (("greenSpaceId", "green_space_id"), ("maintenanceTeamId", "maintenance_team_id")):
        value = request.args.get(name)
        if value is not None:
            conditions.append(f"p.{column}=:{column}")
            params[column] = parse_id(value)
    status = request.args.get("reviewStatus")
    if status is not None:
        conditions.append("p.review_status=:status")
        params["status"] = choice(status, ("PENDING", *REVIEW_DECISIONS))
    try:
        page = int(request.args.get("page", "1"))
        size = int(request.args.get("size", "50"))
    except ValueError:
        abort(422)
    if not 1 <= page <= 2_147_483_647 or not 1 <= size <= 100:
        abort(422)
    with app_database_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT p.* FROM maintenance_plan p JOIN green_space g USING (green_space_id) "
            f"WHERE {' AND '.join(conditions)} ORDER BY p.maintenance_plan_id DESC LIMIT :limit OFFSET :offset"
        ), params | {"limit": size, "offset": (page - 1) * size})
        items = [
            {"maintenancePlanId": str(row.maintenance_plan_id), "greenSpaceId": str(row.green_space_id),
             "workType": row.work_type, "cycleType": row.cycle_type, "plannedHours": str(row.planned_hours),
             "maintenanceTeamId": str(row.maintenance_team_id), "isActive": bool(row.is_active),
             "reviewStatus": row.review_status, "reviewedBy": str(row.reviewed_by) if row.reviewed_by else None,
             "reviewedAt": row.reviewed_at.replace(tzinfo=UTC).isoformat() if row.reviewed_at else None}
            for row in rows
        ]
    return jsonify(items=items, page=page, size=size)


@bp.post("")
def create_plan():
    actor = require_user(INSTITUTION)
    data = _data({"greenSpaceId", "maintenanceTeamId", "workType", "cycleType", "plannedHours"})
    values = {
        "green": parse_id(data["greenSpaceId"]), "team": parse_id(data["maintenanceTeamId"]),
        "work": choice(data["workType"], WORK_TYPES), "cycle": choice(data["cycleType"], ("WEEK", "MONTH", "QUARTER")),
        "hours": fixed(data["plannedHours"], 10, 2, minimum=Decimal(0)), "district": institution_district(),
    }
    with app_database_engine().begin() as connection:
        if connection.execute(text(
            f"SELECT 1 FROM green_space g WHERE green_space_id=:green AND {DISTRICT_FILTER} FOR SHARE"
        ), values).first() is None:
            abort(422)
        if connection.execute(text(
            "SELECT 1 FROM maintenance_team WHERE maintenance_team_id=:team FOR SHARE"
        ), values).first() is None:
            abort(422)
        plan = connection.execute(text(
            "INSERT INTO maintenance_plan(green_space_id,maintenance_team_id,work_type,cycle_type,planned_hours) "
            "VALUES (:green,:team,:work,:cycle,:hours)"
        ), values).lastrowid
        record_event(connection, operator_id=int(actor["userAccountId"]), occurred_at=current_app.extensions["clock"](),
                     action="CREATE", object_type="maintenance_plan", object_id=plan, changes={"review_status": "PENDING"})
    return jsonify(maintenancePlanId=str(plan), reviewStatus="PENDING", isActive=False), 201


@bp.post("/<identifier>/review")
def review_plan(identifier: str):
    actor = require_user(INSTITUTION)
    decision = choice(_data({"reviewStatus"})["reviewStatus"], REVIEW_DECISIONS)
    plan = parse_id(identifier)
    actor_id = int(actor["userAccountId"])
    occurred = current_app.extensions["clock"]().astimezone(UTC)
    with app_database_engine().begin() as connection:
        row = connection.execute(text(
            "SELECT p.review_status FROM maintenance_plan p JOIN green_space g USING (green_space_id) "
            f"WHERE p.maintenance_plan_id=:id AND {DISTRICT_FILTER} FOR UPDATE OF p"
        ), {"id": plan, "district": institution_district()}).first()
        if row is None:
            abort(404)
        if row.review_status != "PENDING":
            abort(409)
        connection.execute(text(
            "UPDATE maintenance_plan SET review_status=:state,is_active=:active,"
            "reviewed_by=:actor,reviewed_at=:now WHERE maintenance_plan_id=:id"
        ), {"id": plan, "state": decision, "active": decision == "APPROVED", "actor": actor_id,
            "now": occurred.replace(tzinfo=None)})
        record_event(connection, operator_id=actor_id, occurred_at=occurred, action="REVIEW",
                     object_type="maintenance_plan", object_id=plan, changes={"review_status": decision})
    return jsonify(maintenancePlanId=identifier, reviewStatus=decision, isActive=decision == "APPROVED")
